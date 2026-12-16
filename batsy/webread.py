"""Pages that only exist once a browser has run their JavaScript (DoraHacks' hackathon list, Devfolio, Unstop...).

A real Chromium (Playwright, installed under ~/.local/share/batsy/browsers) opens the public page the way anyone's browser
does, waits for it to settle, scrolls a little so lazy lists load, and returns the visible text with every link kept as
"text (address)". It logs in nowhere, keeps nothing, and does not hide that it is a browser: a site that refuses it is left
alone (the caller gets an empty string).
"""
import html
import logging
import os
import re

log = logging.getLogger("batsy.webread")
BROWSERS = os.path.expanduser("~/.local/share/batsy/browsers")


def render(url: str, wait_ms: int = 6000, scrolls: int = 4, limit: int = 20000) -> str:
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", BROWSERS)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return ""
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            ctx = b.new_context(viewport={"width": 1400, "height": 1000}, locale="en-IN")
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=40000)
            page.wait_for_timeout(wait_ms)
            for _ in range(scrolls):
                page.mouse.wheel(0, 2500)
                page.wait_for_timeout(1200)
            data = page.evaluate("""() => {
                const out = [];
                const walk = (n) => {
                  if (n.nodeType === 3) { const t = n.textContent.trim(); if (t) out.push(t); return; }
                  if (n.nodeType !== 1 || /^(SCRIPT|STYLE|NOSCRIPT|SVG)$/i.test(n.tagName)) return;
                  if (n.tagName === 'A' && n.href) { out.push('['); n.childNodes.forEach(walk); out.push('](' + n.href + ')'); return; }
                  n.childNodes.forEach(walk);
                };
                walk(document.body); return out.join(' ');
            }""")
            b.close()
        return re.sub(r"\s+", " ", html.unescape(data)).strip()[:limit]
    except Exception as e:
        log.info("webread %s: %s", url, str(e)[:160])
        return ""
