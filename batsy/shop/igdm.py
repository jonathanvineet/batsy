"""One approved first message to a business on Instagram, sent from DreamForge's own account in a real browser.

Why a browser: Instagram's official API only lets a business reply to someone who wrote first, never start a conversation. So
this does what a person would do on instagram.com: open the profile, press Message, type the approved text, press Enter. It
is slow on purpose, sends nothing in bulk, and only ever sends a message an admin approved (leads.send checks that first).
Instagram's rules do not allow automating the site, so the account could be limited: the owner chose this knowingly.

The sign-in is done by the owner, once, in a window of their own (`python -m batsy.shop.igdm login`); the browser profile
that keeps it lives in ~/.local/share/batsy/ig-profile and never leaves this machine. The password is never seen or stored here.
"""
import logging
import os
import re
import sys
import time

log = logging.getLogger("batsy.igdm")
BROWSERS = os.path.expanduser("~/.local/share/batsy/browsers")
PROFILE = os.path.expanduser("~/.local/share/batsy/ig-profile")
SHOTS = os.path.expanduser("~/.local/share/batsy/ig-shots")


def _pw():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", BROWSERS)
    from playwright.sync_api import sync_playwright

    return sync_playwright()


def _ctx(p, headless: bool):
    os.makedirs(PROFILE, exist_ok=True)
    return p.chromium.launch_persistent_context(PROFILE, headless=headless, viewport={"width": 1280, "height": 900}, locale="en-IN",
                                                args=["--disable-blink-features=AutomationControlled"] if False else [])


def login() -> None:
    """A visible window for the owner to sign in to Instagram; closing it saves the session."""
    with _pw() as p:
        ctx = _ctx(p, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.instagram.com/accounts/login/")
        print("Sign in to the DreamForge Instagram in the window, then close the window.")
        try:
            page.wait_for_event("close", timeout=900000)
        except Exception:
            pass
        ctx.close()


def signed_in() -> bool:
    if not os.path.isdir(PROFILE):
        return False
    try:
        with _pw() as p:
            ctx = _ctx(p, headless=True)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=40000)
            page.wait_for_timeout(4000)
            ok = page.locator('input[name="username"]').count() == 0 and "login" not in page.url
            ctx.close()
            return ok
    except Exception as e:
        log.info("igdm signed_in: %s", str(e)[:160])
        return False


def send(handle: str, text: str) -> tuple[bool, str]:
    """Open the profile, press Message, type the text, press Enter. Returns (sent, what happened)."""
    handle = re.sub(r"[^A-Za-z0-9._]", "", handle.lstrip("@"))
    if not handle or not text.strip():
        return False, "no handle or no text"
    os.makedirs(SHOTS, exist_ok=True)
    shot = f"{SHOTS}/{handle}-{int(time.time())}.png"
    try:
        with _pw() as p:
            ctx = _ctx(p, headless=True)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(f"https://www.instagram.com/{handle}/", wait_until="domcontentloaded", timeout=40000)
            page.wait_for_timeout(5000)
            if page.locator('input[name="username"]').count() or "login" in page.url:
                ctx.close()
                return False, "Instagram is not signed in"
            for label in ("Not Now", "Not now"):   # the notification / save-login prompts
                b = page.get_by_role("button", name=label)
                if b.count():
                    b.first.click(); page.wait_for_timeout(800)
            btn = page.get_by_role("button", name=re.compile(r"^Message$", re.I))
            if not btn.count():
                btn = page.get_by_text(re.compile(r"^Message$"))
            if not btn.count():
                page.screenshot(path=shot)
                ctx.close()
                return False, f"no Message button on @{handle}'s profile (private, or Instagram changed). Picture: {shot}"
            btn.first.click()
            page.wait_for_timeout(4000)
            for label in ("Not Now", "Not now"):
                b = page.get_by_role("button", name=label)
                if b.count():
                    b.first.click(); page.wait_for_timeout(800)
            box = page.get_by_role("textbox", name=re.compile(r"message", re.I))
            if not box.count():
                box = page.locator('div[contenteditable="true"]')
            if not box.count():
                page.screenshot(path=shot)
                ctx.close()
                return False, f"no message box opened. Picture: {shot}"
            box.first.click()
            page.keyboard.insert_text(text)
            page.wait_for_timeout(800)
            page.keyboard.press("Enter")
            page.wait_for_timeout(5000)
            sent = text.strip()[:40] in page.inner_text("body")
            page.screenshot(path=shot)
            ctx.close()
        return (True, f"sent to @{handle}") if sent else (False, f"typed, but I can't see it in the chat. Picture: {shot}")
    except Exception as e:
        log.warning("igdm send: %s", str(e)[:200])
        return False, f"browser error: {str(e)[:120]}"


# ---- sign in from anywhere: the browser stays on this machine, the owner sees it and types into it from the web page ----
import base64
import queue
import threading

_R = {"thread": None, "q": queue.Queue(), "shot": b"", "at": 0.0, "url": "", "error": ""}
IDLE_STOP = 600   # the remote browser closes itself after 10 minutes without a command


def _remote_loop() -> None:
    try:
        with _pw() as p:
            ctx = _ctx(p, headless=True)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://www.instagram.com/accounts/login/", wait_until="domcontentloaded", timeout=40000)
            last = time.time()
            while time.time() - last < IDLE_STOP:
                try:
                    cmd = _R["q"].get(timeout=0.8)
                except queue.Empty:
                    cmd = None
                try:
                    if cmd:
                        last = time.time()
                        kind = cmd[0]
                        if kind == "stop":
                            break
                        if kind == "click":
                            page.mouse.click(cmd[1], cmd[2])
                        elif kind == "type":
                            page.keyboard.insert_text(cmd[1])
                        elif kind == "key":
                            page.keyboard.press(cmd[1])
                        elif kind == "scroll":
                            page.mouse.wheel(0, cmd[1])
                        page.wait_for_timeout(500)
                    _R["shot"] = page.screenshot(type="jpeg", quality=55)
                    _R["at"], _R["url"] = time.time(), page.url
                except Exception as e:   # a page mid-navigation: try again on the next beat
                    _R["error"] = str(e)[:100]
            ctx.close()
    except Exception as e:
        _R["error"] = str(e)[:160]
        log.warning("igdm remote: %s", e)
    finally:
        _R["thread"], _R["shot"] = None, b""


def remote(cmd: str, **a) -> dict:
    """start | shot | click(x, y) | type(text) | key(name) | scroll(dy) | stop for the web page's sign-in view."""
    running = bool(_R["thread"] and _R["thread"].is_alive())
    if cmd == "start" and not running:
        _R["error"] = ""
        _R["thread"] = threading.Thread(target=_remote_loop, daemon=True, name="igdm-remote")
        _R["thread"].start()
        running = True
    elif cmd in ("click", "type", "key", "scroll", "stop") and running:
        _R["q"].put((cmd, *[a.get(k) for k in {"click": ("x", "y"), "type": ("text",), "key": ("key",), "scroll": ("dy",), "stop": ()}[cmd]]))
    out = {"running": running, "url": _R["url"]}
    if _R["error"]:
        out["note"] = _R["error"]   # not "error": the web server treats that key as a failed request
    if cmd in ("shot", "start", "click", "type", "key", "scroll") and _R["shot"]:
        out["shot"] = base64.b64encode(_R["shot"]).decode()
    return out


if __name__ == "__main__":
    if sys.argv[1:2] == ["login"]:
        login()
    else:
        print("signed in" if signed_in() else "not signed in")
