"""Seeing the PC's screen: screenshots, the window in front, and reading text on this PC (Windows' own OCR)."""
from __future__ import annotations

import asyncio
import io
import logging
import threading

from PIL import Image, ImageGrab

from batsywin import winapi

log = logging.getLogger("batsy.capture")


def screen() -> Image.Image:
    """The screen the mouse is on."""
    l, t, r, b = winapi.monitor_at_mouse()
    return ImageGrab.grab(bbox=(l, t, r, b), all_screens=True).convert("RGB")


def all_screens() -> Image.Image:
    return ImageGrab.grab(all_screens=True).convert("RGB")


def window(hwnd: int | None = None) -> Image.Image:
    """The window in front (what you're working in)."""
    rect = winapi.window_rect(hwnd or winapi.foreground())
    if not rect:
        return screen()
    return ImageGrab.grab(bbox=rect, all_screens=True).convert("RGB")


def jpeg(img: Image.Image, max_edge: int = 2000, quality: int = 85) -> bytes:
    img = img.convert("RGB")
    if max(img.size) > max_edge:
        img = img.copy()
        img.thumbnail((max_edge, max_edge))
    b = io.BytesIO()
    img.save(b, "JPEG", quality=quality)
    return b.getvalue()


# --- OCR: Windows.Media.Ocr (built into Windows 10/11; the winrt-* packages reach it) ---------------------------------
_ocr = {"engine": None, "tried": False}
_ocr_lock = threading.Lock()


def _engine():
    if _ocr["tried"]:
        return _ocr["engine"]
    _ocr["tried"] = True
    try:
        try:
            from winrt.windows.media.ocr import OcrEngine
        except ImportError:
            from winsdk.windows.media.ocr import OcrEngine
        _ocr["engine"] = OcrEngine.try_create_from_user_profile_languages()
    except Exception as e:
        log.warning("Windows OCR isn't available (%s): pip install -r requirements.txt", e)
    return _ocr["engine"]


def ocr_available() -> bool:
    return _engine() is not None


def ocr(img: Image.Image) -> str:
    """The text in a picture, line by line, read on this PC. "" when there's none (or OCR isn't available)."""
    eng = _engine()
    if eng is None:
        return ""
    try:
        try:
            from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
            from winrt.windows.security.cryptography import CryptographicBuffer
        except ImportError:
            from winsdk.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
            from winsdk.windows.security.cryptography import CryptographicBuffer
        img = img.convert("RGBA")
        limit = getattr(eng, "max_image_dimension", 10000) or 10000
        if max(img.size) > limit:
            img.thumbnail((limit, limit))
        buf = CryptographicBuffer.create_from_byte_array(img.tobytes())
        bmp = SoftwareBitmap.create_copy_from_buffer(buf, BitmapPixelFormat.RGBA8, img.width, img.height)
        with _ocr_lock:
            result = asyncio.run(_recognize(eng, bmp))
        return "\n".join(line.text for line in result.lines).strip()
    except Exception as e:
        log.warning("OCR: %s", e)
        return ""


async def _recognize(eng, bmp):
    return await eng.recognize_async(bmp)


# --- the page's address in the browser in front (UI Automation, optional) -------------------------------------------
BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe", "opera.exe", "firefox.exe", "arc.exe"}


def browser_url(hwnd: int, exe: str) -> str:
    if exe.lower() not in BROWSERS:
        return ""
    try:
        import uiautomation as auto
    except ImportError:
        return ""
    try:
        with auto.UIAutomationInitializerInThread():
            win = auto.ControlFromHandle(hwnd)
            bar = win.EditControl(searchDepth=12, foundIndex=1)
            if not bar.Exists(0.3, 0.05):
                return ""
            v = bar.GetValuePattern().Value or ""
    except Exception as e:
        log.debug("url: %s", e)
        return ""
    v = v.strip()
    if not v or " " in v or "." not in v:
        return ""
    return v if "://" in v else "https://" + v
