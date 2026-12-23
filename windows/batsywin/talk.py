"""Hold the talk key (right Ctrl by default; any key or a mouse side button in Settings) and talk; let go and Batsy
answers. Or press once to start and again to send. A tap, or the key used with another key (Ctrl+C), isn't talking;
Esc cancels. The recording goes to the laptop, which transcribes it (macapi /api/mac/voice)."""
from __future__ import annotations

import io
import logging
import threading
import time
import wave

from batsywin import client, config, hotkeys, speech, ui

log = logging.getLogger("batsy.talk")
RATE = 16000


class Talk:
    def __init__(self, hud, bar):
        self.hud, self.bar = hud, bar
        self.stream = None
        self.frames: list = []
        self.started = 0.0
        self.held = False
        self.cancelled = False
        self.level = 0.0
        self.lock = threading.Lock()
        self.limit = None
        hotkeys.on_talk(self.key_down, self.key_up, self.other_key)

    # the key (called from the keyboard / mouse threads)
    def key_down(self):
        self.held = True
        if config.get("talk_toggle") and self.stream is not None:
            self.send(force=True)  # second press: done talking
        else:
            self.start()

    def key_up(self):
        self.held = False
        if not config.get("talk_toggle"):
            self.send(force=False)

    def other_key(self, name: str):
        if self.stream is None:
            return
        self.cancelled = True  # the talk key was a modifier for another key (or Esc: never mind)
        self._close()
        ui.call(self.hud.hide)
        if getattr(self, "shown", False):
            client.listening({"cancel": True})

    # recording
    def start(self):
        try:
            import numpy as np
            import sounddevice as sd
        except Exception as e:
            ui.call(self.hud.flash, f"Talking needs sounddevice and numpy: {e}", "🎙")
            return
        speech.stop()
        with self.lock:
            if self.stream is not None:
                return
            self.frames, self.cancelled, self.started, self.shown = [], False, time.time(), False

            def cb(indata, n, t, status):
                self.frames.append(indata.copy())
                self.level = min(1.0, float(np.sqrt(np.mean((indata.astype(np.float32) / 32768) ** 2))) * 8)

            try:
                self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", callback=cb)
                self.stream.start()
            except Exception as e:
                self.stream = None
                ui.call(self.hud.flash, f"Couldn't open the microphone: {e}", "🎙")
                return
        self.limit = threading.Timer(120, lambda: self.send(force=True))  # two minutes at most
        self.limit.daemon = True
        self.limit.start()
        # shown only once it's clearly a hold, so a tap doesn't flash anything
        ui.call(lambda: ui.root.after(120, self._show))

    def _show(self):
        if self.stream is None or not (self.held or config.get("talk_toggle")):
            return
        self.hud.listening()
        self.shown, self.ticks = True, 0
        client.listening({"on": True})  # the laptop's overlay shows it too
        self._meter()

    def _meter(self):
        if self.stream is None:
            return
        self.hud.level(self.level)
        self.ticks = getattr(self, "ticks", 0) + 1
        if self.ticks % 4 == 0:
            client.listening({"level": round(self.level, 3)})
        ui.root.after(80, self._meter)

    def _close(self):
        with self.lock:
            s, self.stream = self.stream, None
        if self.limit:
            self.limit.cancel()
            self.limit = None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:
                pass

    def send(self, force: bool):
        if self.stream is None:
            return
        held = time.time() - self.started
        self._close()
        shown, self.shown = getattr(self, "shown", False), False
        if shown:  # the laptop was told: let go (or never mind, below)
            client.listening({"cancel": True} if self.cancelled or held < (0.5 if force else float(config.get("min_hold") or 0.15))
                             or not self.frames else {})
        if self.cancelled or held < (0.5 if force else float(config.get("min_hold") or 0.15)) or not self.frames:
            ui.call(self.hud.hide)
            return
        import numpy as np

        pcm = np.concatenate(self.frames).astype("int16").tobytes()
        if len(pcm) < RATE * 2 * 0.3:
            ui.call(self.hud.hide)
            return
        b = io.BytesIO()
        with wave.open(b, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm)
        ui.call(self.hud.thinking, "")
        threading.Thread(target=self._ask, args=(b.getvalue(),), daemon=True).start()

    def _ask(self, audio: bytes):
        try:
            heard, say = client.voice(audio)
        except Exception as e:
            ui.call(self.hud.answer, "", str(e))
            return
        ui.call(self.hud.answer, heard, say)
        ui.call(self.bar.record, heard, say)
        if config.get("speak_here"):
            speech.say(say)
