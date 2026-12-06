"""Clap clap: two sharp claps toggle the light (batsy/home.py), no wake word needed.

Like the kill word it has its own copy of the microphone (Ears.tap), so it never takes audio from the voice loop.
A clap is a sharp burst out of a quiet room that dies almost at once (speech and music don't): loud peak, far above
the background, quiet frame before it, and gone within ~100 ms. Two of those 0.2 to 0.9 s apart, and nothing a moment
later (applause or a beat isn't a double clap), switch the light. It doesn't listen while Batsy is talking or working.
"""
import collections
import logging
import queue
import threading
import time

import numpy as np

log = logging.getLogger("batsy.clap")

# measured from Jonathan's real claps on the USB mic (6 Dec): peaks ~31,000 (the mic's limit), ~20x the room, ringing
# 100-210 ms (the room's echo), 0.30-0.37 s apart. The room's other sharp sounds peak 6,000-16,000.
MIN_PEAK = 20000       # int16 sample peak
OVER_BACKGROUND = 6    # a clap's 10 ms slice vs the room (8 missed claps by a hair)
QUIET_BEFORE = 2.5     # some of the 30 ms before must be near the room level (not mid-sentence)
DECAY = 0.35           # it must fade to this fraction of its loudest...
DECAY_MS = 300         # ...within this long (it used to demand a fade in 50 ms: every real clap was refused)
GAP = (0.12, 0.9)      # seconds between the two claps (fast ones ~0.15 s; closer, this mic hears one long clap)
SETTLE = 0.9           # wait this long after the second clap: no third, and saying "Batsy" (whose "ts"/"sy" can pass
                       # as two claps) has woken Batsy by then, which cancels it
CALM_BEFORE = 1.5      # seconds before the first clap with at most one other sharp sound (music, a video, typing, tapping:
                       # a stream of them made two land like a double clap and the light flipped by itself)


DIP = 0.55             # through this mic a clap rings ~130 ms at full loudness; a fast pair shows as a dip below
                       # this fraction between two loud stretches (17,000 -> 6,000 -> 17,000)
JUMP = 1.5             # a clap's start: its 10 ms slice is this much louder than the quietest of the 30 ms before
SLICE = 160            # 10 ms at 16 kHz


MIN_TOP = 12000        # loudest 10 ms of a clap on the USB mic: his claps 14,000-21,000, his speech under 11,000
MIN_TOP_BY_MIC = {"usb-Generic": 12000, "Lenovo": 8000}  # the webcam mic hears his claps at 8,000-15,000
MIN_CENTRE = 1800      # Hz: claps are a hiss-like burst centred ~2,000-2,250 Hz; "Batsy" ~1,500, the room ~1,200
MAX_LOW = 0.08         # share of energy under 500 Hz: claps 1-3%, speech ~17%, a tap on the desk is mostly thump


def sounds_like_clap(x: np.ndarray) -> tuple[bool, int, float]:
    """(is it a clap's sound, pitch centre Hz, low share) for the first ~40 ms of a candidate. Taps and words were
    loud and short enough to pass as claps; their sound gives them away."""
    if len(x) < 256:
        return True, 0, 0.0
    s = np.abs(np.fft.rfft(x * np.hanning(len(x)))) + 1e-9
    f = np.fft.rfftfreq(len(x), 1 / 16000)
    centre, low = float((s * f).sum() / s.sum()), float(s[f < 500].sum() / s.sum())
    return centre >= MIN_CENTRE and low <= MAX_LOW, int(centre), low


def _slices(frame: bytes) -> list[tuple[float, float, np.ndarray]]:
    """The frame as 10 ms slices, each (loudness, peak). A clap is over in ~10 ms: whole 80 ms frames sank it into
    the USB mic's fan noise, and 50 ms frames blurred a fast second clap into the first one's echo."""
    a = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
    k = len(a) // SLICE
    if not k:
        return []
    s = a[:k * SLICE].reshape(k, SLICE)
    return list(zip(np.sqrt((s ** 2).mean(1)).tolist(), np.abs(s).max(1).tolist(), s))


class Clap(threading.Thread):
    def __init__(self, ears, busy, on_double, mic=lambda: ""):
        super().__init__(daemon=True, name="clap")
        self.mic = mic  # the microphone in use now: the loudness bar depends on it
        self.frames = ears.tap()
        self.busy, self.on_double = busy, on_double
        self.levels = collections.deque(maxlen=500)  # the last 5 s of 10 ms slices: the room's level
        self._told = 0.0
        self.loud: collections.deque[float] = collections.deque(maxlen=64)  # sharp sounds that weren't claps
        self.trail: collections.deque[tuple[float, float]] = collections.deque(maxlen=400)  # (time, loudness) 4 s

    def _quiet_around(self, first: float, second: float, bg: float) -> bool:
        """A real double clap sits in a quiet moment: near-silence just before the first and just after the second.
        Inside a word or sentence ("emancipated" passed as two claps) there's talking on either side."""
        before = [e for t, e in self.trail if first - 0.4 <= t < first - 0.05]
        after = [e for t, e in self.trail if second + 0.3 <= t < second + 0.6]
        b = float(np.median(before)) if before else 0.0
        a = float(np.median(after)) if after else 0.0
        if b > bg * QUIET_BEFORE or a > bg * QUIET_BEFORE:
            log.info("double clap ignored: sound around it (before %.0f, after %.0f, room %.0f): talking?", b, a, bg)
            return False
        return True

    def _confirm(self, claps: list, began: float, head: list, seen: dict, top: float) -> None:
        """A loud, short sound: a clap only if it's as loud as one and sounds like one (not a tap or a word)."""
        bar = next((v for k, v in MIN_TOP_BY_MIC.items() if k in (self.mic() or "")), MIN_TOP)
        if top < bar:
            self.loud.append(began)
            log.info("short and sharp, but too quiet for a clap: %.0f (needs %d): a word?", top, bar)
            return
        ok, centre, low = sounds_like_clap(np.concatenate(head))
        if not ok:
            self.loud.append(began)
            log.info("loud and short, but not a clap's sound: centre %d Hz (needs %d), low %.0f%% (max %.0f%%)",
                     centre, MIN_CENTRE, low * 100, MAX_LOW * 100)
            return
        claps.append(began)
        seen["claps"] += 1
        log.info("clap (%d so far): centre %d Hz, low %.0f%%, top %.0f", len(claps), centre, low * 100, top)

    def run(self) -> None:
        hist: collections.deque[float] = collections.deque(maxlen=3)  # the last 30 ms
        candidate = None  # [loudest, when it started, has it started fading, its first 40 ms]
        claps: list[float] = []
        seen = {"frames": 0, "busy": 0, "claps": 0, "t": time.monotonic()}  # a line every 5 minutes: is it hearing?
        while True:
            if time.monotonic() - seen["t"] > 300:
                log.info("listening for claps: %d frames in 5 min (%d skipped, Batsy busy), %d claps heard",
                         seen["frames"], seen["busy"], seen["claps"])
                seen.update(frames=0, busy=0, claps=0, t=time.monotonic())
            try:
                frame = self.frames.get(timeout=1)
            except queue.Empty:
                continue
            seen["frames"] += 1
            if self.busy():  # Batsy's own voice and keyboard taps aren't claps
                seen["busy"] += 1
                hist.clear()
                candidate, claps = None, []
                continue
            now = time.monotonic()
            sl = _slices(frame)
            bg = max(float(np.percentile(self.levels, 20)), 30.0) if len(self.levels) > 100 else None
            for i, (e, peak, raw) in enumerate(sl):
                t = now - (len(sl) - i) * SLICE / 16000
                self.levels.append(e)
                self.trail.append((t, e))
                onset = bool(bg) and peak >= MIN_PEAK and e > bg * OVER_BACKGROUND and \
                    e > JUMP * min(hist, default=0.0) and (not hist or min(hist) < bg * QUIET_BEFORE or candidate
                                                            or claps and t - claps[-1] < GAP[1])
                if candidate is not None:
                    top, began, dipped, head = candidate
                    if len(head) < 4:
                        head.append(raw)
                    if dipped and e > top * 0.8 and peak >= MIN_PEAK:
                        # loud again after a dip: a fast second clap landing in the first one's ~130 ms ring
                        self._confirm(claps, began, head, seen, top)
                        candidate = [e, t, False, [raw]]
                    elif e < top * DECAY:  # faded fast: a clap, not a word or a note
                        candidate = None
                        self._confirm(claps, began, head, seen, top)
                    elif (t - began) * 1000 > DECAY_MS:
                        candidate = None
                        self.loud.append(began)
                        log.info("loud sound, not a clap: didn't fade (%.0f -> %.0f)", top, e)
                    else:
                        candidate = [max(top, e), began, dipped or e < top * DIP, head]
                elif onset:
                    candidate = [e, t, False, [raw]]
                elif bg and peak >= MIN_PEAK and (not self.loud or t - self.loud[-1] > 0.1):
                    self.loud.append(t)  # loud but not a clap's start: it blocks a double clap just after
                    if t - self._told > 2:  # (and why, for tuning)
                        self._told = t
                        log.info("loud sound, not a clap: %.0f (needs %.0f and a jump from %.0f), peak %.0f",
                                 e, bg * OVER_BACKGROUND, min(hist, default=0.0), peak)
                hist.append(e)

            claps = [c for c in claps if now - c < GAP[1] + SETTLE]
            if len(claps) >= 3:  # applause or a beat
                claps = [claps[-1]]
            if len(claps) == 2 and GAP[0] <= claps[1] - claps[0] <= GAP[1] and now - claps[1] >= SETTLE \
                    and candidate is None:
                first, second, claps = claps[0], claps[1], []
                if bg and not self._quiet_around(first, second, bg):
                    continue
                noisy = [c for c in self.loud if first - CALM_BEFORE <= c < first - 0.15]
                if len(noisy) >= 2:
                    log.info("double clap ignored: %d other sharp sounds just before (music, tapping?)", len(noisy))
                    continue
                log.info("double clap")
                try:
                    self.on_double()
                except Exception:
                    log.exception("clap")
            elif len(claps) == 2 and not GAP[0] <= claps[1] - claps[0] <= GAP[1]:
                claps = [claps[1]]
