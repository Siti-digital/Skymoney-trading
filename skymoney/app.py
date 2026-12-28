"""The desktop window. The page is handed to the window as text, so there is no
local web server for other programs or websites to talk to. Closing it leaves the
program running behind an icon beside the clock (desktop.py)."""

from __future__ import annotations

import logging
import os
import secrets
import sys
from logging.handlers import RotatingFileHandler

from . import APP_NAME, desktop
from .paths import data_dir, resource


def page(extra_head: str = "", connect: str = "'none'") -> str:
    """One self-contained document. Only scripts carrying this run's nonce execute."""
    nonce = secrets.token_urlsafe(18)
    read = lambda name: resource("ui", name).read_text("utf-8")  # noqa: E731
    policy = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; img-src data:; connect-src {connect}; "
              "base-uri 'none'; form-action 'none'")
    return (read("index.html").replace("{{policy}}", policy).replace("{{style}}", read("app.css")).replace("{{head}}", extra_head)
            .replace("{{script}}", "\n".join(map(read, ("charts.js", "automation.js", "app.js")))).replace("{{nonce}}", nonce))


def setup_logging() -> None:
    handler = RotatingFileHandler(data_dir() / "skymoney.log", maxBytes=500_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger = logging.getLogger("skymoney")
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)


def single_instance():
    """Two copies would race on the same orders, so allow one. The lock is
    released by the operating system even after a crash."""
    f = open(data_dir() / "skymoney.lock", "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return f


# pywebview's own version of this builds each function from text.
CREATE_API = """
window.pywebview._createApi = list => list.forEach(({ func }) => {
  const pv = window.pywebview; let n = 0; pv._returnValuesCallbacks[func] = {};
  pv.api[func] = (...args) => new Promise((resolve, reject) => { const id = String(++n); pv._checkValue(func, resolve, reject, id); pv._jsApiCallback(func, args, id); });
});
"""


def without_eval(window) -> None:
    """pywebview builds the bridge and returns results by running text as code.
    The content policy blocks that on Linux. These replacements do the same
    jobs without it, so the policy can stay strict on every system."""
    run = window.run_js
    window.run_js = lambda script: run(script + CREATE_API if "_createApi: function" in script else script)
    window.evaluate_js = lambda script, callback=None: window.run_js(script)


def main() -> int:
    if sys.stdout is None:  # windowed .exe has no console
        sys.stdout = sys.stderr = open(os.devnull, "w")
    setup_logging()
    lock, hidden = single_instance(), desktop.HIDDEN in sys.argv
    if lock is None and (hidden or desktop.wake()):  # the running copy comes to the front
        return 0
    import webview

    from .api import Api
    if lock is None:
        webview.create_window(APP_NAME, html="<body style='background:#0b0d0d;color:#e4e7e2;font:16px system-ui;padding:40px'>Skymoney is already running.",
                              width=420, height=160)
        webview.start()
        return 1
    webview.settings["ALLOW_DOWNLOADS"] = False
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
    api, testing = Api(), "--self-test" in sys.argv
    window = webview.create_window(APP_NAME, html=page(), js_api=api, width=1480, height=900, min_size=(1100, 680), background_color="#0b0d0d",
                                   hidden=hidden and desktop.WINDOWS and not testing)
    without_eval(window)
    window.events.closed += api._close
    if testing:
        from .selftest import attach
        attach(window)
    elif icon := desktop.tray(window, api._doing, api._unfinished):
        api._desktop = icon.notify
        desktop.listen(api._stop, icon.show)
    api._start()
    webview.start(private_mode=True, gui="qt" if sys.platform.startswith("linux") else None)
    return 0
