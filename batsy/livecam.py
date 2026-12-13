"""The printer camera as live video: the camera loop (presence.py) publishes each picture here, the app's stream
(phone.py /api/camera/stream) hands it to every viewer the moment it exists.

  no viewer      the loop decodes nothing for it (the camera's own JPEGs are only kept for the timelapse)
  a viewer       each camera picture is decoded at half size (the JPEG decoder's cheap "reduced" mode), re-encoded
                 once, and given to everyone watching: ~30 pictures a second, which is all this camera makes
"""
import threading
import time

cond = threading.Condition()
jpg = b""         # the newest picture, ready to send
seq = 0           # counts up with every picture
viewers = 0       # open streams right now
beat = 0.0        # when the camera loop last read a picture (the camera is alive)


def publish(data: bytes) -> None:
    global jpg, seq
    with cond:
        jpg, seq = data, seq + 1
        cond.notify_all()


def heartbeat() -> None:
    global beat
    beat = time.time()


def alive() -> bool:
    return time.time() - beat < 5


def wait_new(last: int, timeout: float = 1.0) -> tuple[bytes, int]:
    with cond:
        cond.wait_for(lambda: seq != last, timeout=timeout)
        return jpg, seq


def add(n: int) -> None:
    global viewers
    with cond:
        viewers = max(0, viewers + n)
