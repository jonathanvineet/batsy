"""The bits of Win32 Batsy needs (ctypes only): the window in front, idle time, the lock screen, DPI, the clipboard's
change counter, no-focus windows, start at login, one copy running."""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

IS_WIN = sys.platform == "win32"
if IS_WIN:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi")


def dpi_aware() -> None:
    """Real pixels everywhere (screenshots, window rectangles and Tk all agree)."""
    if not IS_WIN:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def foreground() -> int:
    return user32.GetForegroundWindow() if IS_WIN else 0


def title(hwnd: int) -> str:
    if not hwnd:
        return ""
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def process_path(hwnd: int) -> str:
    """The program behind a window: C:\\...\\Code.exe."""
    if not hwnd:
        return ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def pid_of(hwnd: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def app_name(exe_path: str) -> str:
    """ "Visual Studio Code" from its exe's version info, else "Code"."""
    base = os.path.splitext(os.path.basename(exe_path))[0]
    if not exe_path or not IS_WIN:
        return base
    try:
        ver = ctypes.WinDLL("version")
        size = ver.GetFileVersionInfoSizeW(exe_path, None)
        if not size:
            return base
        buf = ctypes.create_string_buffer(size)
        ver.GetFileVersionInfoW(exe_path, 0, size, buf)
        p, n = ctypes.c_void_p(), wintypes.UINT()
        ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(p), ctypes.byref(n))
        langs = []
        if n.value >= 4:
            arr = ctypes.cast(p, ctypes.POINTER(ctypes.c_ushort * 2)).contents
            langs.append(f"{arr[0]:04x}{arr[1]:04x}")
        for lang in langs + ["040904b0", "040904e4"]:
            for field in ("FileDescription", "ProductName"):
                if ver.VerQueryValueW(buf, f"\\StringFileInfo\\{lang}\\{field}", ctypes.byref(p), ctypes.byref(n)) \
                        and n.value:
                    s = ctypes.wstring_at(p, n.value - 1).strip()
                    if s:
                        return s
    except Exception:
        pass
    return base


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """The window's visible rectangle (without the invisible resize border)."""
    if not hwnd:
        return None
    r = RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:  # DWMWA_EXTENDED_FRAME_BOUNDS
        if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
    if r.right - r.left < 20 or r.bottom - r.top < 20:
        return None
    return r.left, r.top, r.right, r.bottom


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]


def monitor_at_mouse(work: bool = False) -> tuple[int, int, int, int]:
    """The screen the mouse is on (its work area: without the taskbar)."""
    if not IS_WIN:
        return 0, 0, 1440, 900
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    hmon = user32.MonitorFromPoint(pt, 2)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    r = mi.rcWork if work else mi.rcMonitor
    return r.left, r.top, r.right, r.bottom


def virtual_screen() -> tuple[int, int, int, int]:
    """All screens together: x, y, width, height."""
    if not IS_WIN:
        return 0, 0, 1440, 900
    return (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77), user32.GetSystemMetrics(78),
            user32.GetSystemMetrics(79))


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds() -> float:
    if not IS_WIN:
        return 0.0
    li = LASTINPUTINFO()
    li.cbSize = ctypes.sizeof(li)
    user32.GetLastInputInfo(ctypes.byref(li))
    return max(0, (kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0


def locked() -> bool:
    """The lock screen is up (or the screen saver, or a UAC prompt: no reading then)."""
    if not IS_WIN:
        return False
    h = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
    if not h:
        return True
    try:
        return not user32.SwitchDesktop(h)
    finally:
        user32.CloseDesktop(h)


def clipboard_seq() -> int:
    return user32.GetClipboardSequenceNumber() if IS_WIN else 0


def no_activate(tk_window) -> None:
    """A window that shows on top but never takes the keyboard from what you're doing."""
    if not IS_WIN:
        return
    try:
        hwnd = user32.GetParent(tk_window.winfo_id()) or tk_window.winfo_id()
        GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST = -20, 0x08000000, 0x80, 0x8
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)
    except Exception:
        pass


def round_corners(tk_window, dark: bool = True, border: int | None = None) -> None:
    """Windows 11's own look for a window: rounded corners, dark title / frame, a hairline border. (Windows 10: no-op.)"""
    if not IS_WIN:
        return
    try:
        hwnd = user32.GetParent(tk_window.winfo_id()) or tk_window.winfo_id()
        def put(attr: int, value: int) -> None:
            v = ctypes.c_int(value)
            dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
        put(33, 2)                      # DWMWA_WINDOW_CORNER_PREFERENCE: DWMWCP_ROUND
        put(20, 1 if dark else 0)       # DWMWA_USE_IMMERSIVE_DARK_MODE
        if border is not None:
            put(34, border)             # DWMWA_BORDER_COLOR (0x00BBGGRR)
    except Exception:
        pass


def bring_to_front(tk_window) -> None:
    """Windows won't let a background app take focus; this is the allowed way (we're answering a hotkey)."""
    if not IS_WIN:
        return
    try:
        hwnd = user32.GetParent(tk_window.winfo_id()) or tk_window.winfo_id()
        user32.keybd_event(0x12, 0, 0, 0)  # a tap of Alt unlocks SetForegroundWindow
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


_mutex = []


def single_instance(name: str = "BatsyWindowsApp") -> bool:
    if not IS_WIN:
        return True
    h = kernel32.CreateMutexW(None, False, name)
    _mutex.append(h)
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command() -> str:
    """How to start this app: Batsy.exe if it's built, else pythonw Batsy.pyw."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = sys.executable
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return f'"{pyw}" "{os.path.join(here, "Batsy.pyw")}"'


def start_at_login(on: bool) -> None:
    if not IS_WIN:
        return
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "Batsy", 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, "Batsy")
            except FileNotFoundError:
                pass
