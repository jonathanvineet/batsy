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

from batsy.voice.ears import FRAMES_PER_SEC

log = logging.getLogger("batsy.clap")

# measured from Jonathan's real claps on the USB mic (6 Dec): peaks ~31,000 (the mic's limit), ~20x the room, ringing
# 100-210 ms (the room's echo), 0.30-0.37 s apart. The room's other sharp sounds peak 6,000-16,000.
MIN_PEAK = 20000       # int16 sample peak
OVER_BACKGROUND = 6    # onset loudness (loudest 10 ms) vs the room (8 missed claps by a hair)
QUIET_BEFORE = 2.5     # the frame before must be near the room level (not mid-sentence)
DECAY = 0.35           # it must fade to this fraction of its loudest...
DECAY_MS = 300         # ...within this long (it used to demand a fade in 50 ms: every real clap was refused)
GAP = (0.2, 0.9)       # seconds between the two claps
SETTLE = 0.6           # no third clap this soon after the second
CALM_BEFORE = 1.5      # seconds before the first clap with at most one other sharp sound (music, a video, typing, tapping:
                       # a stream of them made two land like a double clap and the light flipped by itself)


def _level(frame: bytes) -> tuple[float, float]:
    """(loudness, peak). Loudness is the loudest 10 ms slice, not the whole 80 ms frame: a clap is over in ~10 ms,
    and averaged over the frame it sank into the fan noise of the USB mic (room ~1,150, claps missed)."""
    a = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
    if not a.size:
        return 0.0, 0.0
    n = 160  # 10 ms at 16 kHz
    k = len(a) // n
    burst = np.sqrt((a[:k * n].reshape(k, n) ** 2).mean(1)).max() if k else np.sqrt(np.mean(a * a))
    return float(burst), float(np.abs(a).max())


class Clap(threading.Thread):
    def __init__(self, ears, busy, on_double):
        super().__init__(daemon=True, name="clap")
        self.frames = ears.tap()
        self.busy, self.on_double = busy, on_double
        self.levels = collections.deque(maxlen=FRAMES_PER_SEC * 5)
        self._told = 0.0
        self.loud: collections.deque[float] = collections.deque(maxlen=64)  # times of every sharp sound

    def run(self) -> None:
        recent: collections.deque[float] = collections.deque(maxlen=3)  # rms of the last 3 frames
        candidate = None  # (loudest so far, frames since onset, when it started)
        claps: list[float] = []
        while True:
            try:
                frame = self.frames.get(timeout=1)
            except queue.Empty:
                continue
            if self.busy():  # Batsy's own voice and keyboard taps aren't claps
                recent.clear()
                candidate, claps = None, []
                continue
            rms, peak = _level(frame)
            self.levels.append(rms)
            bg = max(float(np.percentile(self.levels, 20)), 30.0) if len(self.levels) > FRAMES_PER_SEC else None
            now = time.monotonic()

            if candidate is not None:  # does the burst fade fast enough to be a clap (not a word or a note)?
                top, age, start = candidate
                age, top = age + 1, max(top, rms)
                if rms < top * DECAY:
                    candidate = None
                    claps.append(start)
                    log.info("clap (%d so far)", len(claps))
                elif age * 1000 / FRAMES_PER_SEC > DECAY_MS:
                    candidate = None
                    self.loud.append(start)
                    log.info("loud sound, not a clap: didn't fade (%.0f -> %.0f)", top, rms)
                else:
                    candidate = (top, age, start)
            elif bg and peak >= MIN_PEAK and rms > bg * OVER_BACKGROUND and recent and \
                    (recent[-1] < bg * QUIET_BEFORE or len(recent) > 1 and recent[-2] < bg * QUIET_BEFORE):
                candidate = (rms, 0, now)  # (quiet one or two frames back: a clap can start at a frame's very end)
            elif bg and peak >= MIN_PEAK:  # loud but not a clap's start: a sharp sound that blocks a double clap
                self.loud.append(now)
                if now - self._told > 2:  # (and why, for tuning)
                    self._told = now
                    log.info("loud sound, not a clap: burst %.0f (needs %.0f), before %.0f (max %.0f), peak %.0f",
                             rms, bg * OVER_BACKGROUND, recent[-1] if recent else 0, bg * QUIET_BEFORE, peak)
            recent.append(rms)

            claps = [t for t in claps if now - t < GAP[1] + SETTLE]
            if len(claps) >= 3:  # applause or a beat
                claps = [claps[-1]]
            if len(claps) == 2 and GAP[0] <= claps[1] - claps[0] <= GAP[1] and now - claps[1] >= SETTLE:
                first, claps = claps[0], []
                noisy = [t for t in self.loud if first - CALM_BEFORE <= t < first - 0.15]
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
