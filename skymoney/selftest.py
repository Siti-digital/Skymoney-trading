"""`Skymoney --self-test`: opens the real window, checks that the page, the
bridge, live data and the content policy all work in this build, writes the
result to selftest.json in the data folder, and closes."""

from __future__ import annotations

import json
import threading
import time

from .paths import data_dir

PROBE = """JSON.stringify({nav: document.querySelectorAll('#nav button').length, top: document.getElementById('top').innerText,
main: document.getElementById('main').innerText.slice(0, 200), toasts: document.getElementById('toasts').innerText})"""


def attach(window) -> None:
    def run():
        out = {"ok": False}
        try:
            for _ in range(80):
                time.sleep(0.5)
                raw = window.evaluate_js(PROBE)
                if not raw:
                    continue
                out.update(json.loads(raw))
                if out["nav"] == 17 and "NIFTY" in out["top"] and "SENSEX" in out["top"] and "Account" in out["top"]:
                    out["ok"] = True
                    break
            for _ in range(60):  # the plain list must be there before any analysis
                out["listed"] = window.evaluate_js("document.querySelectorAll('#main tr.raw').length") or 0
                if out["listed"]:
                    break
                time.sleep(0.5)
            # A real scan, pressed through the page like a user would.
            window.evaluate_js("[...document.querySelectorAll('#main button')].find(b => b.innerText === 'Analyse').click()")
            rows = 0
            for _ in range(180):
                time.sleep(0.5)
                rows = window.evaluate_js("document.querySelectorAll('#main tr.pick:not(.raw)').length") or 0
                if rows >= 40:
                    break
            out["scan_rows"] = rows
            out["first_row"] = window.evaluate_js("(document.querySelector('#main tbody tr') || {}).innerText || ''")
            out["ok"] = out["ok"] and rows >= 40 and out["listed"] > 0
            # An injected script without this run's nonce must not execute.
            window.evaluate_js("(()=>{const s=document.createElement('script');s.textContent='window.__leak=1';document.body.append(s)})()")
            out["policy_blocks_scripts"] = window.evaluate_js("window.__leak === undefined")
            from . import vault
            out["vault"] = vault.persistent()
        except Exception as exc:
            out["error"] = f"{type(exc).__name__}: {exc}"
        (data_dir() / "selftest.json").write_text(json.dumps(out, indent=1), "utf-8")
        window.destroy()
    window.events.loaded += lambda: threading.Thread(target=run, daemon=True).start()
