"""Speaker check: Batsy only answers the enrolled voice, so song vocals, the TV, or its own voice coming back
through the mic don't trigger it. Local (sherpa-onnx + a WeSpeaker model); off until you say "learn my voice"."""
import logging

import numpy as np

from batsy.config import DATA_DIR, MODELS_DIR

log = logging.getLogger("batsy.voiceprint")

PRINT_PATH = DATA_DIR / "voiceprint.npy"


class VoicePrint:
    def __init__(self, cfg):
        self.cfg = cfg
        self.extractor = None
        self.owner: np.ndarray | None = None
        self.last_score = 0.0
        model = MODELS_DIR / cfg.get("voice.speaker_model")
        if not model.exists():
            log.info("speaker model not at %s; answering any voice", model)
            return
        try:
            import sherpa_onnx

            self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
                sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=2))
        except Exception as e:
            log.warning("speaker check unavailable (%s)", e)
            return
        if PRINT_PATH.exists():
            self.owner = np.load(PRINT_PATH)

    @property
    def available(self) -> bool:
        return self.extractor is not None

    @property
    def active(self) -> bool:
        return self.available and self.owner is not None

    def embed(self, audio: np.ndarray) -> np.ndarray:
        s = self.extractor.create_stream()
        s.accept_waveform(sample_rate=16000, waveform=audio.astype(np.float32) / 32768.0)
        s.input_finished()
        v = np.array(self.extractor.compute(s), dtype=np.float32)
        return v / (np.linalg.norm(v) + 1e-9)

    def is_owner(self, audio: np.ndarray | None, strict: bool = False) -> bool:
        """True if this sounds like you (or no voice is enrolled). strict: the bar for waking Batsy up, where a
        video or TV voice must not get through (your real "Batsy ..." commands all score 0.79+)."""
        if not self.active or audio is None or audio.size < 16000 // 2:
            return True
        score = float(self.embed(audio) @ self.owner)
        self.last_score = score  # how sure it was (a follow-up that's clearly you is a reply, not talk to others)
        ok = score >= (self.cfg.get("voice.speaker_match_wake") if strict else self.cfg.get("voice.speaker_match"))
        log.info("speaker score %.2f (%s)", score, "you" if ok else "not you; ignoring")
        if score >= 0.8 and audio.size >= 16000:  # surely you: a little of it into the print, so it keeps up with
            self.owner = self.owner * 0.95 + self.embed(audio) * 0.05  # new rooms, distances and microphones
            self.owner /= np.linalg.norm(self.owner) + 1e-9
            np.save(PRINT_PATH, self.owner)
        return ok

    def only_you(self, audio: np.ndarray, win: float = 1.0, hop: float = 0.5) -> np.ndarray:
        """Keep just the stretch of a recording that's your voice (1 s slices, first to last that sound like you):
        music, a video or someone else talking before or after you is dropped. The whole recording when it can't tell."""
        if not self.active or audio is None or audio.size < 16000 * 2:
            return audio
        w, h = int(16000 * win), int(16000 * hop)
        try:  # a 1 s slice scores less surely than a sentence: a stranger's slices reached 0.75 against 0.5
            bar = float(self.cfg.get("voice.speaker_match_slice"))
        except (KeyError, TypeError, ValueError):
            bar = 0.72
        scores = {i: float(self.embed(audio[i:i + w]) @ self.owner) for i in range(0, max(1, audio.size - w + 1), h)}
        best = max(scores.values())
        # yours = close to your own best moment in this very recording (the absolute bar alone failed on a new mic,
        # and someone else talking after you, "Google Classroom", got transcribed as part of your request)
        yours = [i for i, sc in scores.items() if sc >= min(bar, best - 0.2) and sc >= 0.4]
        if not yours:
            return audio
        start, end = max(0, yours[0] - h // 2), min(audio.size, yours[-1] + w + h // 2)
        if end - start < audio.size - 16000 // 4:
            log.info("kept your voice: %.1f-%.1f s of %.1f s", start / 16000, end / 16000, audio.size / 16000)
        return audio[start:end]

    def enroll(self, clips: list[np.ndarray]) -> None:
        v = np.mean([self.embed(c) for c in clips], axis=0)
        self.owner = v / (np.linalg.norm(v) + 1e-9)
        np.save(PRINT_PATH, self.owner)

    def forget(self) -> None:
        self.owner = None
        PRINT_PATH.unlink(missing_ok=True)
