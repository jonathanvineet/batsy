"""Microphone input: always-on wake word spotting (Vosk, offline) and utterance recording with a simple VAD."""
import collections
import json
import logging
import queue
import threading
import re
import time

import numpy as np

from batsy.config import MODELS_DIR

log = logging.getLogger("batsy.ears")

RATE = 16000
BLOCK = 800  # 50 ms frames
FRAMES_PER_SEC = RATE // BLOCK


def rms(frame: bytes) -> float:
    a = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(a * a))) if a.size else 0.0


class Ears:
    def __init__(self, cfg):
        import sounddevice as sd
        from vosk import KaldiRecognizer, Model, SetLogLevel

        SetLogLevel(-1)
        self.cfg = cfg
        model_dir = MODELS_DIR / cfg.get("voice.vosk_model")
        if not model_dir.exists():
            raise RuntimeError(f"Vosk model missing at {model_dir}. Run install.sh.")
        self.model = Model(str(model_dir))
        self.wake_words = [w.lower() for w in cfg.get("voice.wake_words")]
        # Vosk only spots in-vocabulary phrases ("batsy" itself isn't one; "bat see"/"betsy" catch it).
        # The full list is still used to confirm the wake word in the Whisper transcript.
        grammar = self.wake_words
        if hasattr(self.model, "find_word"):  # vosk >= 0.3.45; older versions just log a warning
            grammar = [w for w in grammar if all(self.model.find_word(x) >= 0 for x in w.split())]
        self.wake = KaldiRecognizer(self.model, RATE, json.dumps(grammar + ["[unk]"]))
        self._peaks: collections.deque = collections.deque(maxlen=60)  # recent speech peaks (the auto mic gain)
        self._gain = 6.0  # a start that suits the webcam; it follows from there
        self.cancel = threading.Event()  # "stop" while recording: end the recording now
        self.spotter = None  # the dedicated "Batsy" keyword spotter (batsy/voice/wake.py); Vosk is the fallback
        self.wake_source = None  # which fired last: "personal", "kws" (answer at once) or "vosk" (check first)
        self.personal = None  # trained on your own "Batsy"s (batsy/voice/personal.py)
        self.load_personal()
        try:
            from batsy.voice import wake

            if wake.available():
                self.spotter = wake.Spotter()
        except Exception as e:
            log.warning("keyword spotter unavailable (%s); using Vosk only", e)
        self.q: queue.Queue[bytes] = queue.Queue()
        self.taps: list[queue.Queue[bytes]] = []  # other listeners' own copy of every frame (the kill word)
        self.history = collections.deque(maxlen=FRAMES_PER_SEC * 3)  # pre-roll buffer
        # Background level = a low percentile of the last few seconds, so it follows the room both ways
        # (a fan spinning up must raise it, or every frame looks like speech and recording never ends).
        self.levels = collections.deque(maxlen=FRAMES_PER_SEC * 5)
        self.stream = None
        self.last_frame = time.monotonic()
        self.next_retry = 0.0
        self.retry_delay = 5.0
        try:
            self._open()
        except Exception as e:
            # Keep the assistant alive if the selected/default input is absent at boot.
            # The audio loop's watchdog will retry after start().
            self.stream = None
            self.next_retry = time.monotonic() + self.retry_delay
            log.error("microphone unavailable at startup: %s", e)

    def _open(self) -> None:
        import sounddevice as sd

        self.stream = sd.RawInputStream(
            samplerate=RATE, blocksize=BLOCK, dtype="int16", channels=1,
            device=self.cfg.get("voice.input_device"), callback=self._callback,
        )

    def _gain_for(self, a: np.ndarray) -> float:
        """Automatic mic gain. The Lenovo webcam's microphone is ~10x quieter than the laptop's was (your "Batsy" peaks
        at ~1,500 instead of ~17,000, 2026-12-13): the wake word came late, the voiceprint scored you 0.4-0.5 and
        commands went unheard. The gain follows how loud you really are (the 90th percentile of recent speech peaks)
        and aims at 9,000; a loud mic stays at 1 (it only ever amplifies), and silence never raises it."""
        fixed = self.cfg.get("voice.mic_gain")
        if fixed:
            return float(fixed)
        peak = float(np.abs(a).max()) if a.size else 0.0
        if peak > 500:  # speech-like, not the room
            self._peaks.append(peak)
            if len(self._peaks) >= 10:
                target = 9000.0 / float(np.percentile(self._peaks, 90))
                self._gain += (min(max(target, 1.0), 12.0) - self._gain) * 0.05  # slowly: no pumping
        return self._gain

    def _callback(self, indata, frames, time_info, status):
        self.last_frame = time.monotonic()
        frame = bytes(indata)
        a = np.frombuffer(frame, np.int16)
        g = self._gain_for(a)
        if g > 1.02:
            frame = np.clip(a.astype(np.float32) * g, -32768, 32767).astype(np.int16).tobytes()
        self.q.put(frame)
        for tap in self.taps:
            try:
                tap.put_nowait(frame)
            except queue.Full:  # that listener fell behind: never hold up the microphone
                pass

    def tap(self) -> queue.Queue[bytes]:
        """A queue that gets every frame too, without taking any from the voice loop."""
        q: queue.Queue[bytes] = queue.Queue(maxsize=FRAMES_PER_SEC * 5)
        self.taps.append(q)
        return q

    def start(self) -> None:
        if self.stream is not None:
            self.stream.start()
        self.last_frame = time.monotonic()

    def close(self) -> None:
        try:
            if self.stream is not None:
                self.stream.stop()
                self.stream.close()
        except Exception:
            pass

    def reopen(self) -> bool:
        """The microphone went quiet (suspend/resume, USB mic replugged, PipeWire restarted): start it again.
        PortAudio only sees new devices after a re-init, so do that too."""
        import sounddevice as sd

        log.warning("microphone stopped delivering audio; reopening it")
        self.close()
        try:
            sd._terminate()
            sd._initialize()
            self._open()
            self.start()
            self.retry_delay = 5.0
            self.next_retry = 0.0
            log.info("microphone reopened")
            return True
        except Exception as e:
            log.error("microphone still unavailable: %s", e)
            self.next_retry = time.monotonic() + self.retry_delay
            self.retry_delay = min(self.retry_delay * 2, 60.0)
            return False

    def _watchdog(self) -> None:
        now = time.monotonic()
        if now - self.last_frame > 4 and now >= self.next_retry:
            self.reopen()

    def drain(self) -> None:
        try:
            while True:
                self.q.get_nowait()
        except queue.Empty:
            pass
        self.wake.Reset()
        if self.spotter is not None:
            self.spotter.reset()
        if self.personal is not None:
            self.personal.reset()

    def read(self, timeout: float = 0.5) -> bytes | None:
        try:
            frame = self.q.get(timeout=timeout)
        except queue.Empty:
            self._watchdog()
            return None
        self.history.append(frame)
        self.levels.append(rms(frame))
        return frame

    def threshold(self) -> float:
        noise = float(np.percentile(self.levels, 20)) if len(self.levels) >= FRAMES_PER_SEC else 200.0
        return max(noise * 3.0, 300.0)

    def _hit(self, text: str) -> bool:
        text = " " + text.lower() + " "
        return any(f" {w} " in text for w in self.wake_words)

    def load_personal(self) -> None:
        from batsy.voice import personal

        try:
            self.personal = personal.Detector() if personal.available() else None
        except Exception as e:
            log.warning("personal wake model unusable (%s)", e)
            self.personal = None

    def wake_hit(self, frame: bytes, strict: bool = False) -> bool:
        """Feed a frame to the wake spotter. strict=True waits for a finished phrase (fewer false hits,
        used while Batsy is talking)."""
        if self.personal is not None and self.personal.hit(frame):
            self.wake.Reset()
            self.wake_source = "personal"
            return True
        if self.spotter is not None and self.spotter.hit(frame):
            self.wake.Reset()
            self.wake_source = "kws"
            log.info("wake word heard (keyword spotter)")
            return True
        self.wake_source = "vosk"
        if self.wake.AcceptWaveform(frame):
            hit = self._hit(json.loads(self.wake.Result()).get("text", ""))
        elif strict:
            return False
        else:
            hit = self._hit(json.loads(self.wake.PartialResult()).get("partial", ""))
        if hit:
            self.wake.Reset()
            log.info("wake word heard")
        return hit

    def preroll(self, seconds: float) -> list[bytes]:
        n = int(seconds * FRAMES_PER_SEC)
        return list(self.history)[-n:]

    def live_recognizer(self):
        """A full-vocabulary recognizer for showing words on screen as they're spoken."""
        from vosk import KaldiRecognizer

        return KaldiRecognizer(self.model, RATE)

    def record_utterance(self, start_timeout: float, preroll: list[bytes] | None = None,
                         end_silence: float | None = None, max_seconds: float = 15,
                         on_frame=None, min_speech: float = 0.0) -> np.ndarray | None:
        """Record until the speaker goes quiet. Returns int16 samples, or None if nobody spoke.
        on_frame(frame, level, speaking) is called for every frame (drives the overlay).
        min_speech: until this many seconds of speech are heard, a pause has to be longer (1.6 s) to end the
        recording. Right after the wake word that's just the tail of "Batsy": people pause, then say the command."""
        frames = list(preroll or [])
        end_silence = end_silence or self.cfg.get("voice.end_silence")
        thresh = self.threshold()
        started, silent, waited, total, spoken = False, 0, 0, 0, 0
        last_loud = 0
        peaks: list[float] = []
        levels: list[float] = []  # the last 3 s: their quiet stretches are the room (music on the speaker...)
        self.cancel.clear()
        while total < max_seconds * FRAMES_PER_SEC:
            frame = self.read(timeout=1.0)
            if self.cancel.is_set():  # "stop" pressed: drop this recording
                self.cancel.clear()
                return None
            if frame is None:
                continue
            frames.append(frame)
            total += 1
            level = rms(frame)
            levels = (levels + [level])[-FRAMES_PER_SEC * 3:]
            room = float(np.percentile(levels, 20)) if len(levels) >= FRAMES_PER_SEC else 0.0
            # speech is what stands clearly above the room right now: with music playing the fixed threshold never
            # went quiet, and every request recorded its full 15 s before Batsy answered
            # and once you're talking, only what's near your own loudness counts: you're close to the mic, the music
            # is across the room (its peaks, 1,400, kept beating the fixed bar between your words, 3,000-6,800)
            voice = sorted(peaks)[-3] if len(peaks) >= 3 else 0.0
            loud = level > max(thresh, room * 1.6, voice * 0.2)
            if on_frame and on_frame(frame, level / (thresh * 6), started or loud) is True and started:
                break  # (the caller knows you've finished: your voice ended over music)
            if not started:
                if loud:
                    started, silent = True, 0
                else:
                    waited += 1
                    if waited > start_timeout * FRAMES_PER_SEC:
                        return None
                    if len(frames) > FRAMES_PER_SEC * 3 + len(preroll or []):
                        frames.pop(len(preroll or []))  # keep a short lead-in, not all the waiting
                continue
            silent = 0 if loud else silent + 1
            spoken += loud
            if loud:
                peaks = (peaks + [level])[-40:]  # your recent loud moments (the 3rd loudest: one bang doesn't count)
            if loud:
                last_loud = len(frames)
            pause = end_silence if spoken >= min_speech * FRAMES_PER_SEC else max(end_silence, 1.6)
            if silent > pause * FRAMES_PER_SEC:
                break
        self.wake.Reset()
        if started and last_loud:  # the quiet tail after you stopped: recognisers invent words in it
            frames = frames[:min(len(frames), last_loud + int(FRAMES_PER_SEC * 0.3))]
        return np.frombuffer(b"".join(frames), dtype=np.int16)


# How speech recognizers (Parakeet especially) spell "Batsy". Only used to confirm a wake word Vosk already
# spotted, never to wake Batsy. Vosk fires on almost any speech, so this check is what really decides. "That's it"
# is how Parakeet often hears you; it only counts as the first words (see strip_wake_word).
TRANSCRIPT_ALIASES = ["thats it", "thatsy", "matty", "matsy", "latzy", "lattsy", "patsy", "batty", "baxy", "bassy",
                      "betsy", "bitsy", "pasty"]
# What may come before the wake word: "hey Batsy", "okay Batsy", "um, Batsy".
LEAD_INS = {"hey", "hi", "hello", "ok", "okay", "oh", "ah", "yo", "um", "uh", "so", "mm", "mmhmm", "hmm", "and"}


# How "Batsy" comes out when said quickly in one breath with the question ("Fatigue, who am I?")
QUICK_ALIASES = [a for a in TRANSCRIPT_ALIASES if not a.startswith("that")] + ["fatigue", "bachy", "batchy", "badsy",
                                                                                 "batsi"]


def wake_somewhere(text: str, wake_words: list[str]) -> bool:
    """For the check right after the wake word fired: is "Batsy" anywhere in these ~2.5 s? Looser than
    strip_wake_word on purpose: the clip starts before you spoke ("Mm-hmm. Batsy, ...") and a quick "Batsy, who am
    I" in one breath comes out mangled; both were thrown away as false wakes, so you had to pause after the name."""
    import difflib

    words = [re.sub(r"[^a-z]", "", w.lower()) for w in text.split()]
    targets = [w.replace(" ", "") for w in wake_words] + QUICK_ALIASES
    for i, w in enumerate(words):
        pair = w + words[i + 1] if i + 1 < len(words) and len(w) <= 4 and len(words[i + 1]) <= 4 else ""  # "bat see"
        for cand in (w, pair):
            if cand and any(cand == t or (len(cand) >= 4 and difflib.SequenceMatcher(None, cand, t).ratio() >= 0.8)
                            for t in targets):
                return True
    return False


def strip_wake_word(text: str, wake_words: list[str]) -> tuple[bool, str]:
    """Find the wake word at the start of a transcript. Returns (found, rest_of_command)."""
    import difflib

    words = text.split()
    norm = [re.sub(r"[^a-z]", "", w.lower()) for w in words]
    # 0.85: "batsee" for "bat see" passes; "but see" (0.83) and "bet so" (0.8) don't.
    targets = [(w.replace(" ", ""), 0.85) for w in wake_words]
    # Recogniser spellings only count when nearly exact: "that" must not pass for "thatsy".
    targets += [(w.replace(" ", ""), 0.86) for w in TRANSCRIPT_ALIASES]

    def score(cand: str) -> float:
        """How far past its own threshold the best target is (>= 0 means it's the wake word). A shorter word never
        counts, or "it's" passes for "bitsy" and "bats"/"pats"/"bits" for "batsy"; one letter longer may."""
        return max((difflib.SequenceMatcher(None, cand, t).ratio() - need for t, need in targets
                    if len(t) <= len(cand) <= len(t) + 1), default=-1.0) if cand else -1.0

    for i in range(min(len(words), 3)):
        if i and norm[i - 1] not in LEAD_INS:  # "Then as such it's ..." isn't calling Batsy
            break
        # Take two words only when they match better than one ("bat see"), not "Batsy, what" -> "batsywhat".
        best, span = max((score("".join(norm[i:i + n])), -n) for n in (1, 2))
        if best >= 0:
            return True, " ".join(words[i - span:]).lstrip(" ,.!?-")
    return False, text
