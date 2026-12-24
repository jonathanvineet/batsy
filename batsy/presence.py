"""Batsy sees you: the Lenovo webcam watched quietly in the background (never in private mode).

  presence    ~2 looks a second at low resolution: is Jonathan here (faces.py)? Away = no sign of him for 10 min.
  greeting    back after 30+ min (seen for ~2 s, not walking past): one short welcome with what matters now
  hand signs  (MediaPipe, once installed) held ~1 s, only while he's in view:
                👍 yes / 👎 no to Batsy's question · ✋ stop talking · ☝️ listen (no "Batsy")
                ✌️ light on/off · ✊ music play/pause · 🤟 good night
  private     "private mode" lets go of the camera (its light goes off) until "you can watch again"

Frames never leave the laptop. The newest one is kept at RUN_DIR/batsy-presence.jpg, so "look at me" and
"who am I" use it instead of fighting this for the camera.
"""
import logging
import re
import threading
import time

import numpy as np

from batsy.config import DATA_DIR, MODELS_DIR

log = logging.getLogger("batsy.presence")
PRIVATE = DATA_DIR / "private_mode"
PAUSED = DATA_DIR / "recognition_paused"   # the camera looks at something else (the printer): no faces, no signs, no "away"
GESTURES = MODELS_DIR / "faces" / "gesture_recognizer.task"
AWAY_AFTER = 600          # s without seeing him: he's away
SEEN_FILE = DATA_DIR / "last_seen"   # the last time the camera saw him (a restart keeps it)
GREET_AFTER = 600         # s away before a welcome back (was 30 min, plus 30 min since the last one: back after 29, nothing)
HOLD = 2                  # the same sign this many checks in a row (~0.4 s)
COOLDOWN = 3.0            # s before the same sign counts again


def frame_path():
    from batsy.camera_view import RUN_DIR

    return RUN_DIR / "batsy-presence.jpg"


def printer_cam() -> bool:
    """The camera is watching the printer (a timelapse is running, or people-recognition is paused): fixed exposure, full size."""
    from batsy import timelapse

    return bool(timelapse.active()) or PAUSED.exists()


def private() -> bool:
    return PRIVATE.exists()


_release = threading.Event()  # the camera window wants the camera: let go of it
_free = threading.Event()


def release(wait: float = 3.0) -> None:
    """Called before the camera window opens: the watcher closes the camera and waits for the window to finish
    (screen.camera_pid), then takes it back."""
    _free.clear()
    _release.set()
    _free.wait(wait)


def is_night() -> bool:
    h = time.localtime().tm_hour
    return h >= 18 or h < 7


def enhance(img):
    """A dim frame (the room after 6 pm, one lamp): the dark parts lifted (CLAHE on brightness, then a little gamma)
    so a face and a hand still show. Bright frames are left as they are."""
    import cv2

    lum = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    m = float(lum.mean())
    if m >= 90:
        return img
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    lab[:, :, 0] = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(lab[:, :, 0])
    out = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    if m < 50:  # very dark: lift the shadows further
        g = 0.6
        out = cv2.LUT(out, np.array([((i / 255.0) ** g) * 255 for i in range(256)], dtype=np.uint8))
    return out


class Presence(threading.Thread):
    def __init__(self, app):
        super().__init__(daemon=True, name="presence")
        self.app = app
        self.here = False
        self.last_seen = time.time()  # (on start: as if just seen, so a restart doesn't greet)
        self.seen_streak = 0
        self.greeted = 0.0
        self._greet_lock = threading.Lock()
        self.sign, self.sign_n, self.sign_t = None, 0, {}
        self.gestures = None

    # --- the camera ------------------------------------------------------------------------------------------------
    def _open(self):
        import cv2

        from batsy.camera_view import find_camera

        dev = self.app.cfg.get("camera.device")
        cap = cv2.VideoCapture(int(dev if dev is not None else find_camera(self.app.cfg.get("camera.name"))), cv2.CAP_V4L2)
        from batsy import timelapse

        self.tl_mode = printer_cam()  # watching the printer: the camera's best picture, and the camera's own JPEGs untouched
        if self.tl_mode:  # 1920x1080 as MJPEG (30 a second); CONVERT_RGB off = the camera's JPEG bytes as they come
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(cv2.CAP_PROP_CONVERT_RGB, 0)
            cap.set(cv2.CAP_PROP_FPS, 30)
        ph = int(self.app.cfg.get("camera.printer_height") or 1080)  # 1080: stills for content (this camera gives ~15 a second there); 720: 30 a second
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, round(ph * 16 / 9) if self.tl_mode else 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, ph if self.tl_mode else 360)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self.dev = f"/dev/video{int(dev if dev is not None else find_camera(self.app.cfg.get('camera.name')))}"
        self.gain_level = 0
        self.film_exp, self.film_trim = None, 0
        subprocess_set = __import__("subprocess").run  # a fresh start: no boost until the room asks for it
        # the picture at its normal settings (brightness had been left at its maximum, 64: everything washed out),
        # and 50 Hz mains (India) so lamps don't flicker
        subprocess_set(["v4l2-ctl", "-d", self.dev, "--set-ctrl=gain=0,backlight_compensation=3,brightness=0,contrast=32,"
                        "saturation=53,sharpness=3,gamma=106,power_line_frequency=1"], capture_output=True)
        if self.tl_mode:
            # a fixed, lower exposure and white balance for the whole film: the automatic ones brighten and dim as the
            # head and the light move, and the film flickers (and the white wall behind the printer burns out)
            exp = int(self.app.cfg.get("camera.timelapse_exposure") or 100)  # units of 0.1 ms: 300 = 30 ms, three 50 Hz cycles: no flicker, keeps 30 fps; was (60 was too dark, 150 a bit dim)
            subprocess_set(["v4l2-ctl", "-d", self.dev, f"--set-ctrl=auto_exposure=1,exposure_time_absolute={exp},"
                            "white_balance_automatic=1,backlight_compensation=0,sharpness=4"],
                           capture_output=True)
        else:
            subprocess_set(["v4l2-ctl", "-d", self.dev, "--set-ctrl=auto_exposure=3,white_balance_automatic=1"],
                           capture_output=True)
        return cap

    def _tune_film(self, small) -> None:
        """The timelapse's exposure follows the print: white filament on a dark bed burns out at the exposure a dark
        part needs. Every ~20 s it looks at how much of the picture is pure white (or too dark) and steps the exposure
        through the flicker-free values (multiples of 10 ms under 50 Hz lamps), then trims the brightness; a change holds a minute."""
        import subprocess

        import cv2
        import numpy as np

        now = time.time()
        if now - getattr(self, "film_t", 0) < 20 or now - getattr(self, "film_changed", 0) < 60:
            return
        self.film_t = now
        g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        burnt = float((g >= 250).mean())
        p99 = float(np.percentile(g, 99))
        mean = float(g.mean())
        steps = (100, 200, 300)
        exp = getattr(self, "film_exp", None) or int(self.app.cfg.get("camera.timelapse_exposure") or 100)
        trim = getattr(self, "film_trim", 0)
        if burnt > 0.012:  # white blown out: darker
            if exp > steps[0]:
                exp = max(s for s in steps if s < exp)
            elif trim > -24:
                trim -= 8
            else:
                return
        elif p99 < 175 and mean < 70:  # everything dim: brighter
            if trim < 0:
                trim += 8
            elif exp < steps[-1]:
                exp = min(s for s in steps if s > exp)
            else:
                return
        else:
            return
        self.film_exp, self.film_trim, self.film_changed = exp, trim, now
        subprocess.run(["v4l2-ctl", "-d", getattr(self, "dev", "/dev/video0"),
                        f"--set-ctrl=exposure_time_absolute={exp},brightness={trim}"], capture_output=True)
        log.info("timelapse camera: %.1f%% burnt white, brightest %d, average %d: exposure %d, brightness %d",
                 burnt * 100, p99, mean, exp, trim)

    def _tune(self, raw) -> None:
        """The camera follows the room, not the clock: it measures how bright the picture is and steps the gain
        (brightness boost) up in the dark and down when the light comes on (6 pm's fixed night settings blew the
        picture out once the lamp was on). Checked every ~2 s, with a margin so it doesn't flicker."""
        import subprocess

        import cv2

        from batsy import faces

        now = time.time()
        if now - getattr(self, "tuned_t", 0) < 2:
            return
        self.tuned_t = now
        lum = float(cv2.cvtColor(raw, cv2.COLOR_BGR2GRAY).mean())
        level = getattr(self, "gain_level", 0)
        # one step multiplies the picture ~3x (a dark room reads 40, boosted 120): "too bright" must mean far brighter than
        # a boosted dark room (190+), or it steps back and forth every two seconds; and a change holds for 45 s
        if now - getattr(self, "gain_changed", 0) < 45:
            return
        if lum < 45 and level < 2:
            level += 1  # dark: boost a step
        elif lum > 190 and level > 0:
            level -= 1  # the light came on (too bright with the boost on): back a step
        else:
            return
        self.gain_changed = now
        self.gain_level = level
        gain, back, bright = ((0, 3, 0), (35, 5, 15), (70, 6, 30))[level]
        subprocess.run(["v4l2-ctl", "-d", getattr(self, "dev", "/dev/video0"),
                        f"--set-ctrl=gain={gain},backlight_compensation={back},brightness={bright}"], capture_output=True)
        faces.night(level > 0)
        log.info("camera: room brightness %.0f, gain %d", lum, gain)

    def _gesture_model(self):
        if self.gestures is None:
            try:
                import mediapipe as mp
                from mediapipe.tasks.python import vision
                from mediapipe.tasks.python.core.base_options import BaseOptions

                self.gestures = vision.GestureRecognizer.create_from_options(vision.GestureRecognizerOptions(
                    base_options=BaseOptions(model_asset_path=str(GESTURES)), num_hands=1))
                self._mp = mp
                log.info("hand signs on")
            except Exception as e:
                log.info("hand signs off (%s): pip install mediapipe", e)
                self.gestures = False
        return self.gestures or None

    def run(self) -> None:
        import cv2

        from batsy import faces
        from batsy.tools import screen

        cap = None
        while True:
            try:
                if private() or screen.camera_pid() or _release.is_set():  # private, or the window wants it: hands off
                    if cap is not None:
                        cap.release()
                        cap = None
                    _free.set()
                    if _release.is_set():
                        time.sleep(8)  # the window opens meanwhile; then camera_pid() keeps it ours to leave alone
                        _release.clear()
                    else:
                        time.sleep(2)
                    continue
                if cap is None:
                    cap = self._open()
                    for _ in range(3):
                        cap.read()
                if not getattr(self, "tl_mode", False):
                    cap.grab()  # skip the frame waiting in the queue: always the newest (a queued one was a look behind)
                ok, img = cap.read()  # (a timelapse camera runs flat out at its 30 pictures a second: the live card is video)
                live = None
                if ok and getattr(self, "tl_mode", False):
                    from batsy import livecam, timelapse

                    livecam.heartbeat()
                    fc = getattr(self, "fcount", None)
                    if fc is None or time.time() - fc[0] > 20:  # how many pictures the camera really gives a second
                        if fc:
                            log.info("camera: %.1f pictures/s (%dx%d)", fc[1] / (time.time() - fc[0]), cap.get(cv2.CAP_PROP_FRAME_WIDTH), cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                        fc = self.fcount = [time.time(), 0]
                    fc[1] += 1
                    timelapse.tick(self.app)
                    if printer_cam() != self.tl_mode:
                        cap.release()  # a timelapse began or ended, or recognition was switched: reopen the right way
                        cap = None
                        continue
                    timelapse.capture(img)  # the camera's own JPEG goes to disk as it is (no decode, no second compression)
                    raw = img.ndim == 2  # (1, N) bytes: the JPEG itself
                    dec = (lambda flag: cv2.imdecode(img, flag)) if raw else None
                    now = time.time()
                    small = None
                    if livecam.viewers > 0:  # somebody is watching: half-size decode (the JPEG decoder's cheap mode), one encode, to all
                        half = dec(cv2.IMREAD_REDUCED_COLOR_2) if raw else cv2.resize(img, (960, 540), interpolation=cv2.INTER_AREA)
                        if half is not None:
                            okj, buf = cv2.imencode(".jpg", half, [cv2.IMWRITE_JPEG_QUALITY, 75])
                            if okj:
                                livecam.publish(buf.tobytes())
                            small = cv2.resize(half, (640, 360), interpolation=cv2.INTER_AREA)
                    gap = 0.13 if (self.here and not PAUSED.exists() and self._gesture_model() is not None) else 0.5
                    if now - getattr(self, "pres_t", 0) < gap:
                        continue  # nothing else is needed from this picture
                    self.pres_t = now
                    if small is None:
                        half = dec(cv2.IMREAD_REDUCED_COLOR_2) if raw else cv2.resize(img, (960, 540), interpolation=cv2.INTER_AREA)
                        if half is None:
                            continue
                        small = cv2.resize(half, (640, 360), interpolation=cv2.INTER_AREA)
                    img = small
                    self._tune_film(small)
                elif ok:
                    from batsy import timelapse

                    timelapse.tick(self.app)
                    if printer_cam() != getattr(self, "tl_mode", False):
                        cap.release()  # a timelapse began or recognition was paused: reopen at the right size
                        cap = None
                        continue
                    if img.shape[1] > 640:
                        img = cv2.resize(img, (640, 360), interpolation=cv2.INTER_AREA)
                    self._tune(img)  # (the raw picture: how bright the room really is)
                    img = enhance(img)
                if not ok:
                    cap.release()
                    cap = None
                    time.sleep(5)
                    continue
                cv2.imwrite(str(frame_path()), img, [cv2.IMWRITE_JPEG_QUALITY, 80])
                self.n = getattr(self, "n", 0) + 1
                if PAUSED.exists():  # recognition paused: no faces, no signs, and he isn't "away" meanwhile
                    self.last_seen = time.time()
                    if not getattr(self, "tl_mode", False):
                        time.sleep(0.5)
                    continue
                signs = self.here and self._gesture_model() is not None
                if not signs or self.n % 4 == 0:  # is he still here: ~2 checks a second is plenty (it was every look,
                    if self.here and self.n % 16:  # 132% CPU on a laptop at 96°); who it is only now and then
                        me = bool(faces.faces_only(cv2.resize(img, (320, 180))))
                    else:
                        seen = faces.who(img)
                        me = any(n for n, _, _ in seen)
                        faces.keep_learning(img, seen)  # new light, new angle: kept, so tomorrow it's quicker
                    self._presence(me)
                if signs:
                    self._signs(img)  # hand signs on every look (~25 ms each): a clear sign counts at once
                if not getattr(self, "tl_mode", False):  # (printer-camera mode paces itself: the camera's 30 a second)
                    time.sleep(0.08 if signs else 0.5)  # ~8 looks a second: a clear sign counts within ~0.13 s
            except Exception:
                log.exception("presence")
                time.sleep(5)

    # --- here / away / welcome back -------------------------------------------------------------------------------
    def _presence(self, me: bool) -> None:
        now = time.time()
        if me:
            self.seen_streak += 1
            away = now - self.last_seen
            if not self.here and self.seen_streak >= 2:  # ~1 s in view: here (not walking past)
                self.here = True
                log.info("Jonathan is here (away %.0f min)", away / 60)
                ck = getattr(self.app, "cockpit", None)
                # after good night he's asleep, not away: the camera catching him turning over at 6 am ended night
                # mode and said "welcome back, you've been gone three hours". Until morning: no screen, no voice.
                asleep = ck is not None and getattr(ck, "night", False) and now < getattr(ck, "asleep_until", 0)
                if ck is not None and away >= AWAY_AFTER and not asleep:  # back after being out: night mode ends
                    ck.end_night("you came back")
                if away >= AWAY_AFTER and not asleep:  # questions callers left while he was out: asked now
                    from batsy import phonecall

                    if phonecall._followups():
                        threading.Thread(target=lambda: (time.sleep(8), phonecall.back_home(self.app)), daemon=True,
                                         name="call-followups").start()
                from batsy import missed as _missed

                unheard = bool(_missed.pending())
                if (away >= GREET_AFTER and now - self.greeted > GREET_AFTER or unheard and away >= 120) and not asleep:
                    self.greeted = now
                    threading.Thread(target=self._greet, args=(away,), daemon=True, name="greet").start()
            if self.here and away >= 120 and now - getattr(self, "told_t", 0) > 60:
                from batsy import missed as _m

                if _m.pending():  # out of view for two minutes or more: what Batsy kept quiet about is told now
                    self.told_t = now
                    threading.Thread(target=self._greet, args=(away,), daemon=True, name="catch-up").start()
            if now - getattr(self, "seen_saved", 0) > 5:  # (kept across restarts: "I'm back" must know if he's there)
                self.seen_saved = now
                try:
                    SEEN_FILE.write_text(str(now))
                except OSError:
                    pass
            if self.here:
                self.last_seen = now
        else:
            self.seen_streak = 0
            if self.here and now - self.last_seen > AWAY_AFTER:
                self.here = False
                log.info("Jonathan is away")

    def _greet(self, away: float) -> None:
        app = self.app
        with self._greet_lock:  # the arrival and the catch-up can both fire in one tick: one welcome, not two
            if time.time() - getattr(self, "_greet_done", 0) < 90:
                return
            self._greet_done = time.time()
        for _ in range(15):  # it's mid-sentence or mid-job: wait a moment, don't just give up (he'd get no welcome)
            if not app.busy():
                break
            time.sleep(2)
        else:
            return
        from batsy import missed

        news = missed.pending()
        said, went = None, " No questions."
        left = getattr(app, "left_for", None)
        if left and left.get("place") and time.time() - left["t"] < 12 * 3600:  # he said where he was going
            from batsy import todos_done

            task = todos_done.ask_after(app, left["place"])
            went = (f" He went to {left['place']}." + (f" Ask whether he got this done: \"{task}\" (one short question; "
                    f"don't tell him to go and do it)." if task else " No questions."))
            app.left_for = None
        try:
            from batsy import groq, persona, world
            from batsy.local_brain import who

            if groq.ready():
                msgs = [{"role": "system", "content": persona.PERSONA.format(**who(app.cfg))},
                        {"role": "user", "content": f"{world.block(app, 'company deadlines calls mail todo printer parcels', limit=2400)}\n\n"
                         + ("[While he was away, nobody heard these (tell him, calls first, in your own words, short):]\n"
                            + "\n".join(f"- {x['text'][:260]}" for x in news[:4]) + "\n\n" if news else "")
                         +
                         f"(He just walked back into the room after {round(away / 60)} minutes away. Welcome him back in a "
                         + ("few words, then tell him what he missed: the call first (who said what, and what he has to do "
                            "about it), then anything else; four short spoken sentences at most. "
                            if news else "one short spoken sentence, plus the one thing that matters most right now if there "
                            "is one (a print that finished, a deadline today). ")
                         + f"Only what the facts above say (a print is finished only if they say so; give a deadline as the "
                         f"day count and date they give, never 'tomorrow' unless it is). Mention, don't order: never "
                         f"'you need to' or 'immediately'. Nothing invented.{went})"}]
                said = "".join(groq.stream(msgs, max_tokens=240 if news else 120)).strip()
        except Exception as e:
            log.debug("greet: %s", e)
        if not said or said.upper().startswith("PASS"):
            said = "Welcome back." + (" While you were out: " + " ".join(x["text"][:200] for x in news[:2]) if news else "")
        log.info("welcome back: %s", said)
        app.speaker.say(said)
        app.overlay.say(said)
        try:
            app.brain.note_announcement(said)  # into the chat history: the app and the website show it as written words
            app.phone_event(said)
        except Exception:
            log.exception("welcome: not saved to the chat")
        if news:
            missed.mark_heard(news[:4])  # told: not again

    # --- hand signs ----------------------------------------------------------------------------------------------------
    def _signs(self, img) -> None:
        import cv2

        rec = self._gesture_model()
        if rec is None:
            return
        mp = self._mp
        res = rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(img, cv2.COLOR_BGR2RGB)))
        g = res.gestures[0][0] if res.gestures else None
        name = g.category_name if g and g.score >= 0.6 and g.category_name != "None" else None
        if name != self.sign:
            self.sign, self.sign_n = name, 0
        self.sign_n += 1 if name else 0
        now = time.time()
        self.recent = (getattr(self, "recent", []) + [(name, g.score if g else 0.0)])[-3:]
        if name == "Open_Palm":
            # ✋ stop: HELD, not passing. A hand opening or dropping between signs reads ✋ for a look or two at ~0.6; a
            # deliberate stop stays up: 3 looks in a row averaging 0.70+ (about half a second), or one very clear look
            # (0.85+). (This replaced "0.75 at once, and for 20 s after ☝️ 0.8": a real stop 6 s after ☝️ was ignored.)
            held = len(self.recent) == 3 and all(n == "Open_Palm" for n, _ in self.recent) \
                and sum(sc for _, sc in self.recent) / 3 >= 0.70
            fire = held or g.score >= 0.85
            if not fire and now - getattr(self, "palm_seen", 0) > 2:
                self.palm_seen = now
                log.info("hand sign: ✋ seen, not held yet (%.2f)", g.score)
        else:
            # a clear sign counts at once (a fist from 0.6: it read 0.6-0.85 and waited for a second look); unsure ones
            # twice; and a different sign right after another (a hand between two signs) is ignored for 1.5 s
            need = 1 if g and g.score >= {"Closed_Fist": 0.6}.get(name, 0.7) else HOLD
            last_any = max(self.sign_t.values(), default=0)
            settling = name != getattr(self, "last_sign", None) and now - last_any < 1.5
            fire = bool(name) and self.sign_n == need and not settling
        if name and fire and now - self.sign_t.get(name, 0) > COOLDOWN:
            self.last_sign = name
            self.sign_t[name] = time.time()
            log.info("hand sign: %s (%.2f)", name, g.score)
            threading.Thread(target=self._act, args=(name,), daemon=True, name="hand-sign").start()

    def _act(self, name: str) -> None:
        app = self.app
        if name in ("Thumb_Up", "Thumb_Down"):  # the answer to what Batsy just asked
            app.answer_pending("yes" if name == "Thumb_Up" else "no")
        elif name == "Open_Palm":  # stop: Batsy goes quiet (the music keeps playing: ✊ is for that)
            app.kill("hand sign")
        elif name == "Pointing_Up":  # listen, no "Batsy" needed (loud music): like the push-to-talk key
            app.speaker.stop()
            app.pushed = True
            app.listen_requested.set()
            app.speaker.chime()
            app.overlay.listen(fresh=True)
            log.info("hand sign: listening")
        elif name == "Victory":
            from batsy import home

            home.clap(app)
        elif name == "Closed_Fist":
            _music("toggle")
        elif name == "ILoveYou":  # good night, at once: no "anything tomorrow?" (that's for saying it out loud)
            _music("pause")
            app.speaker.say("Good night.")
            try:
                from batsy import home, vault_daily

                vault_daily.good_night()
                home.off_when_done_speaking(app)
                if getattr(app, "cockpit", None):
                    app.cockpit.good_night()
            except Exception as e:
                log.info("good night by hand: %s", e)


def _music(what: str) -> None:
    try:
        from batsy.config import Config
        from batsy.tools import music

        sp = music.get_spotify(Config.load())
        playing = (sp._req("GET", "/me/player") or {}).get("is_playing")
        if what == "pause" or (what == "toggle" and playing):
            if playing:
                sp.pause()
        else:
            sp.resume()
    except Exception as e:
        log.info("music by hand sign: %s", e)


ON = re.compile(r"^(?:go |turn on |switch to |enter |start )?private(?: mode)?(?: on)?$|^stop (?:watching|looking at) me$|"
                r"^(?:turn off|switch off) (?:the )?camera watching$")
OFF = re.compile(r"^(?:you can (?:watch|see|look)(?: me)? again|(?:end|stop|exit|leave|turn off) private(?: mode)?|"
                 r"private mode off|watch me again|start watching(?: me)?(?: again)?)$")


PLACES = (r"(?:the |my |a )?(?:gym|college|class|classes|school|office|work|shop|market|store|mall|hostel|home|church|"
          r"temple|hospital|lab|library|canteen|mess|beach|park|movies?|friend'?s?(?: place| house)?|[a-z]+'s (?:place|house))")
LEAVING = re.compile(rf"^(?:ok(?:ay)? |so |alright |right )?(?:i'?m|i am)(?: i'?m)? (?:leaving|heading out|going out|off|out)"
                     rf"(?: (?:now|for|to) .+)?$|^(?:ok(?:ay)? |so )?(?:i'?m|i am) (?:going|heading|off) (?:to|for) {PLACES}"
                     rf"(?: now| for .+)?$|^(?:heading|going) (?:out|to {PLACES})$|^(?:bye|see you|see ya|later)"
                     rf"(?: batsy| later| soon| tomorrow)?$|^i(?:'?ll| will) be back(?: .+)?$")


def leaving(app, n: str) -> str:
    """"I'm leaving for the gym": a send-off (one useful reminder at most, no questions about his plans), the music
    paused and the light off, nobody's home. The camera's welcome back greets him when he's back."""
    where = re.search(r"\b(?:for|to) (?:the |my )?(.+)$", n)
    app.left_for = {"place": where.group(1) if where else "", "t": time.time()}  # the welcome back asks how it went
    said = None
    try:
        from batsy import context, groq
        from batsy.local_brain import who
        from batsy.persona import PERSONA

        if groq.ready():
            msgs = [{"role": "system", "content": PERSONA.format(**who(app.cfg))},
                    {"role": "user", "content": f"[What you know right now]\n{context.full(app, talk=False)}\n\n(He's "
                     f"heading out{' to ' + where.group(1) if where else ''} right now. See him off in one short spoken "
                     f"sentence; add one thing to remember only if something is due today or a print needs him. No "
                     f"questions, don't question his plans.)"}]
            said = "".join(groq.stream(msgs, max_tokens=80)).strip()
    except Exception as e:
        log.debug("leaving: %s", e)
    if not said or said.upper().startswith("PASS"):
        said = f"Have a good {'time' if not where else where.group(1).split()[0]}. See you soon."

    def tidy():  # nobody's home: the music stops, the light goes off
        _music("pause")
        try:
            from batsy import home

            if home.lamp_on(app) is not False:
                home.set_lamp(app, False)
        except Exception as e:
            log.info("leaving: light: %s", e)

    threading.Thread(target=tidy, daemon=True, name="leaving").start()
    return said


PAUSE_REC = re.compile(r"^(?:please )?(?:pause|stop|turn off|switch off|disable)(?: the| my)? (?:human |face |people |person )?(?:recog(?:nition|nise|nize|nizing)?|face detection|faces)(?: (?:for now|now))?$")
RESUME_REC = re.compile(r"^(?:please )?(?:resume|start|turn on|switch on|enable|continue)(?: the| my)? (?:human |face |people |person )?(?:recog(?:nition|nise|nize|nizing)?|face detection|faces)(?: again)?$")


def handle(app, n: str) -> str | None:
    if LEAVING.match(n):
        return leaving(app, n)
    if ON.match(n):
        PRIVATE.touch()
        return "Private mode. I've let go of the camera until you say you can watch again."
    if PAUSE_REC.match(n):
        PAUSED.touch()
        return "Okay, I've paused recognising people and hand signs. The camera keeps running."
    if RESUME_REC.match(n):
        PAUSED.unlink(missing_ok=True)
        return "Okay, I'm recognising people again."
    if OFF.match(n):
        PRIVATE.unlink(missing_ok=True)
        return "Okay, I can see again."
    return None
