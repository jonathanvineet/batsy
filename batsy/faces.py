"""Batsy knows your face: OpenCV's YuNet finds faces, SFace turns each into a 128-number fingerprint. Local, instant.

  "learn my face"            ~20 looks at you over a few seconds (turn your head a little), kept in DATA_DIR/faces.json
  "who am I" / "do you recognise me"
  "forget my face"
  who(img)                   [(name or None, score, box)] for every face in a picture
  clip(seconds, n)           a few frames from the camera window, as one picture with timestamps: a short "video"
                             for Claude ("look at me" sees you wave, not one frozen photo)

Models in MODELS_DIR/faces (opencv_zoo: face_detection_yunet_2023mar, face_recognition_sface_2021dec).
"""
import json
import logging
import re
import threading
import time

import numpy as np

from batsy.config import DATA_DIR, MODELS_DIR

log = logging.getLogger("batsy.faces")
DIR = MODELS_DIR / "faces"
STORE = DATA_DIR / "faces.json"
MATCH = 0.363  # cosine: SFace's own same-person bar (0.40 missed him in the 3 am lamp light: 0.40 flat)
_lock = threading.Lock()
_models = {}


def _nets(w: int, h: int):
    import cv2

    with _lock:
        if "rec" not in _models:
            _models["det"] = cv2.FaceDetectorYN.create(str(DIR / "face_detection_yunet_2023mar.onnx"), "", (w, h),
                                                       _models.get("score", 0.8))
            _models["rec"] = cv2.FaceRecognizerSF.create(str(DIR / "face_recognition_sface_2021dec.onnx"), "")
        _models["det"].setInputSize((w, h))
        return _models["det"], _models["rec"]


def night(on: bool) -> None:
    """A dim room: a dimmer face still counts as a face (0.6 instead of 0.8)."""
    _models["score"] = 0.6 if on else 0.8
    if "det" in _models:
        _models["det"].setScoreThreshold(_models["score"])


def faces(img) -> list[tuple[np.ndarray, tuple[int, int, int, int]]]:
    """Every face in a BGR picture: (fingerprint, box), biggest first."""
    h, w = img.shape[:2]
    det, rec = _nets(w, h)
    _, found = det.detect(img)
    out = []
    for f in (found if found is not None else []):
        feat = rec.feature(rec.alignCrop(img, f)).flatten()
        out.append((feat / (np.linalg.norm(feat) + 1e-9), tuple(int(v) for v in f[:4])))
    return sorted(out, key=lambda x: -x[1][2] * x[1][3])


_kept = {"t": 0.0}


def keep_learning(img, seen: list) -> None:
    """Clearly him (0.5+) in a light or angle not stored yet: that look is added (every few minutes at most, up to
    60 looks), so recognising him gets quicker and surer in every room light."""
    if time.time() - _kept["t"] < 300:
        return
    best = max(((n, s) for n, s, _ in seen if n), key=lambda x: x[1], default=None)
    if not best or best[1] < 0.5 or best[1] > 0.8:  # sure it's him, but not a look it already knows well
        return
    feats = faces(img)
    if not feats:
        return
    data = _known()
    looks = data.get(best[0], [])
    data[best[0]] = (looks + [feats[0][0].tolist()])[-60:]
    STORE.write_text(json.dumps(data))
    _kept["t"] = time.time()
    log.info("kept a new look of %s (%.2f): %d stored", best[0], best[1], len(data[best[0]]))


def faces_only(img) -> int:
    """How many faces (no recognising: a fraction of the work)."""
    h, w = img.shape[:2]
    det, _ = _nets(w, h)
    _, found = det.detect(img)
    return 0 if found is None else len(found)


def _known() -> dict[str, list[list[float]]]:
    try:
        return json.loads(STORE.read_text())
    except (OSError, ValueError):
        return {}


def who(img) -> list[tuple[str | None, float, tuple]]:
    known = {n: np.array(v) for n, v in _known().items() if v}
    out = []
    for feat, box in faces(img):
        best, score = None, 0.0
        for name, prints in known.items():
            s = float((prints @ feat).max())  # closest of the stored looks (front, left, right...)
            if s > score:
                best, score = name, s
        out.append((best if score >= MATCH else None, score, box))
    return out


def _frames(app, seconds: float, every: float = 0.25):
    """Camera frames for `seconds`: from the camera window when it's open, else straight from the webcam (no window:
    opening it and waiting cost ~1.5 s before every look)."""
    import cv2

    from batsy.camera_view import FRAME_PATH
    from batsy.tools import screen

    end = time.time() + seconds
    from batsy import presence

    watched = presence.frame_path()
    if not screen.camera_pid() and getattr(getattr(app, "presence", None), "is_alive", lambda: False)() \
            and not presence.private():  # the watcher has the camera: its newest frames
        last = 0.0
        while time.time() < end:
            try:
                m = watched.stat().st_mtime
            except OSError:
                m = 0
            if m and m != last and time.time() - m < 3:
                last = m
                img = cv2.imread(str(watched))
                if img is not None:
                    yield img
            time.sleep(every)
        return
    if screen.camera_pid():
        last = 0.0
        while time.time() < end:
            try:
                m = FRAME_PATH.stat().st_mtime
            except OSError:
                m = 0
            if m and m != last:
                last = m
                img = cv2.imread(str(FRAME_PATH))
                if img is not None:
                    yield img
            time.sleep(every)
        return
    from batsy.camera_view import find_camera

    dev = app.cfg.get("camera.device")
    cap = cv2.VideoCapture(int(dev if dev is not None else find_camera(app.cfg.get("camera.name"))), cv2.CAP_V4L2)
    try:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        for _ in range(4):  # the first frames are dark while exposure settles
            cap.read()
        nxt = 0.0
        while time.time() < end:
            ok, img = cap.read()
            if ok and time.time() >= nxt:
                nxt = time.time() + every
                yield img
    finally:
        cap.release()


def learn(app, name: str) -> str:
    say = app.speaker.say
    say("Look at the camera. Now slowly turn your head a little left, then right.")
    app.speaker.wait_idle(15)
    looks = []
    for img in _frames(app, 9, 0.3):
        got = faces(img)
        if got:
            f = got[0][0]
            if not looks or max(float(np.dot(f, x)) for x in looks) < 0.97:  # a new angle, not the same frame again
                looks.append(f)
    if len(looks) < 5:
        return "I couldn't see your face clearly. Face the camera with some light on you, and say learn my face again."
    data = _known()
    data[name] = [x.tolist() for x in looks[:40]]
    STORE.write_text(json.dumps(data))
    log.info("learned %s's face from %d looks", name, len(looks))
    return f"Got it, I know your face now, {name}. Say who am I to check."


def recognise(app) -> str:
    seen, t0 = {}, time.time()
    for img in _frames(app, 2.5, 0.15):
        for n, s, _ in who(img):
            if n:
                seen[n] = max(seen.get(n, 0), s)
            else:
                seen.setdefault(None, s)
        if any(seen):  # you, clearly: done (it used to watch the full 2.5 s every time)
            break
    log.info("faces looked for %.1f s", time.time() - t0)
    names = [n for n in seen if n]
    if names:
        best = max(names, key=seen.get)
        log.info("recognised %s (%.2f)", best, seen[best])
        return f"You're {best}." + (" There's someone else with you too." if None in seen else "")
    if None in seen:
        return "I can see a face, but I don't know it." if _known() else "I see you, but I haven't learned your face yet. Say learn my face."
    return "I can't see a face right now."


def clip(app, out, seconds: float = 2.4, n: int = 4) -> list[str]:
    """A short video for Claude: n frames over `seconds`, as one 2x2 picture with times on it. The names of the faces
    it knows (for the prompt)."""
    import cv2

    frames = list(_frames(app, seconds, seconds / n))[:n]
    if not frames:
        return []
    while len(frames) < n:
        frames.append(frames[-1])
    h, w = frames[0].shape[:2]
    tiles = []
    for i, f in enumerate(frames):
        f = cv2.resize(f, (w, h))
        cv2.putText(f, f"{i * seconds / (n - 1):.1f}s", (14, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (14, 194, 255), 3)
        tiles.append(f)
    grid = np.vstack([np.hstack(tiles[:2]), np.hstack(tiles[2:4])])
    scale = 1280 / grid.shape[1]
    cv2.imwrite(str(out), cv2.resize(grid, None, fx=scale, fy=scale), [cv2.IMWRITE_JPEG_QUALITY, 82])
    names = set()
    for f in frames:
        names |= {nm for nm, _, _ in who(f) if nm}
    return sorted(names)


LEARN = re.compile(r"^(?:please )?(?:learn|remember|memori[sz]e|save|scan) my face$")
FORGET = re.compile(r"^(?:please )?(?:forget|delete|remove) my face$")
WHO = re.compile(r"^(?:who am i|do you (?:know|recogni[sz]e) (?:me|who i am)|can you recogni[sz]e me|"
                 r"who(?:'s| is) (?:this|that|in front of you|there|here))$")


def handle(app, n: str) -> str | None:
    if LEARN.match(n):
        from batsy.local_brain import who as whoami

        return learn(app, whoami(app.cfg)["user"] or "you")
    if FORGET.match(n):
        STORE.unlink(missing_ok=True)
        return "Okay, I've forgotten your face."
    if WHO.match(n):
        return recognise(app)
    return None
