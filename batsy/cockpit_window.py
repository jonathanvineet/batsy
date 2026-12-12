"""The cockpit's window: full screen over everything, but it never takes the keyboard. It opens after a few seconds
without mouse or keyboard and closes the moment you touch either, so whatever you were typing into keeps the focus
and nothing you type is lost.

JSON lines on stdin: {"cmd": "show"} {"cmd": "hide"} and everything else goes to the page (batsy/ui/cockpit.html):
{"cmd": "data", ...} the whole picture, {"cmd": "listen"|"think"|"say"|"heard"|"level"|"speakwave"|...} Batsy live.
Cockpit mode (no overlay): {"cmd": "image"|"card"|"camera"|"model3d"|"media_clear"} for the media panel; this process
hosts the 3D viewer's scene (batsy/viewer3d.py socket) and the live camera feed, as the overlay did.
Events out on stdout: {"event": "model", "on"} {"event": "measured", "mm"} {"event": "media_closed"}.
"""
import json
import logging
import os
import sys
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from batsy import webui
from batsy.camera_view import FLASH_PATH

log = logging.getLogger("batsy.cockpit")


class Reader(QObject):
    message = Signal(dict)


def emit(ev: dict) -> None:
    try:
        print(json.dumps(ev), flush=True)
    except (BrokenPipeError, OSError):
        pass


class Cockpit(QWidget):
    present = Signal(bool)  # from the 3D socket threads

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Batsy cockpit")
        # on top, no frame, and never the window that gets your keys
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | Qt.Tool)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setStyleSheet("background: #06070a;")
        self.web = webui.Web("cockpit.html", self._ui_event, self)
        self.web.view.setFocusPolicy(Qt.NoFocus)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.web.view)
        self.last_data: dict | None = None
        self.web.on_reload = self._replay
        self.scene = None
        self.model_on = False
        self.camera_path: str | None = None
        self.camera_mtime = 0.0
        self.camera_looking = None
        self.cam_timer = QTimer(self, interval=100, timeout=self._camera_frame)
        self.present.connect(self.show_3d)

    # --- 3D (as in the overlay: the scene answers batsy.viewer3d's socket) -------------------------------------------
    def _ensure_scene(self) -> None:
        if self.scene is not None:
            return
        from batsy import viewer3d

        self.scene = viewer3d.Scene(self.web.send, self.present.emit, lambda: self.web.call("batsy.viewer.snapshot()"))
        viewer3d.serve(self.scene)

    def show_3d(self, on: bool) -> None:
        self.model_on = on
        self.web.send({"cmd": "model3d", "on": on})
        emit({"event": "model", "on": on})

    def _replay(self) -> None:
        if self.last_data:
            self.web.send(self.last_data)
        if self.scene is not None:
            def resync():
                with self.scene.lock:
                    self.scene.sync(reset_camera=True)
                if self.model_on:
                    self.web.send({"cmd": "model3d", "on": True})
            threading.Thread(target=resync, daemon=True).start()
        if self.camera_path:
            self.web.send({"cmd": "camera", "on": True})
            self.camera_mtime = 0.0
        if self.isVisible():
            self.web.send({"cmd": "appear"})

    def _ui_event(self, ev: dict) -> None:
        kind = ev.get("event")
        if kind == "measured":
            if self.scene is not None:
                threading.Thread(target=self.scene.measured, args=(ev.get("mm", 0),), daemon=True).start()
            emit({"event": "measured", "mm": ev.get("mm")})
        elif kind == "model_closed":
            self.model_on = False
            emit({"event": "model", "on": False})
        elif kind == "media_closed":
            self.model_on = False
            emit({"event": "media_closed"})

    def _camera_frame(self) -> None:
        try:
            mtime = os.stat(self.camera_path).st_mtime
        except (OSError, TypeError):
            return
        try:
            looking = FLASH_PATH.exists() and time.time() - FLASH_PATH.stat().st_mtime < 1.5
        except OSError:
            looking = False
        if looking != self.camera_looking:
            self.camera_looking = looking
            self.web.send({"cmd": "camera_caption", "looking": looking})
        if mtime != self.camera_mtime:
            self.camera_mtime = mtime
            self.web.send({"cmd": "frame", "url": f"{webui.file_url(self.camera_path)}?v={mtime}"})

    def handle(self, m: dict) -> None:
        cmd = m.get("cmd")
        if cmd == "show":
            if not self.isVisible():
                self.web.send({"cmd": "appear"})
                self.showFullScreen()
            return
        if cmd == "hide":
            if self.isVisible():
                self.hide()
                self.web.send({"cmd": "away"})
            return
        if cmd == "data":
            self.last_data = m
        if cmd == "image":
            m = {**m, "url": webui.file_url(m.get("path", ""))}
        elif cmd == "model3d":
            self._ensure_scene()
            return
        elif cmd == "camera":
            if m.get("on"):
                self.camera_path, self.camera_mtime, self.camera_looking = m.get("path"), 0.0, None
                self.cam_timer.start()
                self.web.send({"cmd": "camera", "on": True})
                self._camera_frame()
            else:
                self.camera_path = None
                self.cam_timer.stop()
                self.web.send({"cmd": "camera", "on": False})
            return
        elif cmd == "media_clear":
            if m.get("camera") and self.camera_path:
                self.camera_path = None
                self.cam_timer.stop()
            self.model_on = False
        self.web.send(m)


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s cockpit %(levelname)s: %(message)s")
    webui.prepare()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationDisplayName("Batsy cockpit")
    win = Cockpit()
    reader = Reader()

    def handle(m: dict) -> None:
        if m.get("cmd") == "__eof__":
            app.quit()
            return
        try:
            win.handle(m)
        except Exception:
            log.exception("cockpit command %s", m.get("cmd"))

    reader.message.connect(handle)

    def read_stdin() -> None:
        for line in sys.stdin:
            try:
                reader.message.emit(json.loads(line))
            except ValueError:
                pass
        reader.message.emit({"cmd": "__eof__"})

    threading.Thread(target=read_stdin, daemon=True, name="stdin").start()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
