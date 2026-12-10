"""Speaking on the PC (Windows' own voices, through PowerShell's System.Speech: nothing to install)."""
from __future__ import annotations

import subprocess
import sys
import threading

_proc: list = [None]
_lock = threading.Lock()


def say(text: str) -> None:
    text = (text or "").strip()
    if not text or sys.platform != "win32":
        return
    stop()
    from batsywin import config

    rate = max(-10, min(10, int(config.get("speech_rate") or 0)))
    script = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              f"$s.Rate = {rate}; $s.Speak([Console]::In.ReadToEnd())")
    with _lock:
        p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             stdin=subprocess.PIPE, creationflags=0x08000000)  # CREATE_NO_WINDOW
        _proc[0] = p
    try:
        p.stdin.write(text.encode("utf-8", "replace"))
        p.stdin.close()
    except OSError:
        pass


def stop() -> None:
    with _lock:
        p, _proc[0] = _proc[0], None
    if p and p.poll() is None:
        try:
            p.kill()
        except OSError:
            pass
