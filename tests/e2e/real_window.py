"""Open the real app window (pywebview) and drive it from outside, as a final check.

    python tests/e2e/real_window.py                         # from source
    python tests/e2e/real_window.py --exe dist/BurnIT/BurnIT  # a built app

Starts main.py --demo with a throwaway data folder and the browser's remote debugging
switched on, then clicks from first-run setup to a finished burn over the Chrome DevTools
Protocol. Unlike click_through.py this goes through pywebview itself, and the app's own
local server for the page and the audio.

Needs:  pip install websocket-client
Tried on Linux with pywebview's Qt backend (pip install PyQt6 PyQt6-WebEngine qtpy), where it
runs without a screen. On Windows it uses WebView2's WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS
setting instead; that route hasn't been tried yet.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websocket

ROOT = Path(__file__).resolve().parents[2]
PORT = 9333


class Page:
    """Just enough of the DevTools protocol: run JavaScript in the page and collect errors."""

    def __init__(self, ws_url: str):
        self.ws = websocket.create_connection(ws_url, timeout=60, suppress_origin=True)
        self.n, self.events = 0, []
        for method in ("Runtime.enable", "Log.enable"):
            self.send(method)

    def send(self, method: str, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            self.events.append(msg)

    def js(self, expr: str):
        r = self.send("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", expr))
        return r["result"].get("value")

    def wait(self, expr: str, timeout: float = 30):
        end = time.time() + timeout
        while time.time() < end:
            if self.js(expr):
                return
            time.sleep(0.25)
        raise TimeoutError(f"waited {timeout:.0f} s for: {expr}")

    def wait_text(self, text: str, timeout: float = 30):
        self.wait(f"document.body.innerText.toLowerCase().includes({json.dumps(text.lower())})", timeout)

    def click(self, selector: str):
        self.js(f"document.querySelector({json.dumps(selector)}).click()")

    def click_button(self, text: str):
        self.js(f"[...document.querySelectorAll('button')].find(b => b.textContent.includes({json.dumps(text)})).click()")

    def add_link(self, link: str):
        self.js(f"(() => {{ const i = document.querySelector('#url'); i.value = {json.dumps(link)}; i.form.requestSubmit(); }})()")
        time.sleep(0.4)

    def errors(self) -> list[str]:
        found = []
        for e in self.events:
            method, p = e.get("method"), e.get("params", {})
            if method == "Runtime.exceptionThrown":
                found.append("exception: " + str(p.get("exceptionDetails", {}).get("exception", {}).get("description")))
            elif method == "Runtime.consoleAPICalled" and p.get("type") == "error":
                found.append("console: " + " ".join(str(a.get("value", a.get("description"))) for a in p.get("args", [])))
            elif method == "Log.entryAdded" and p.get("entry", {}).get("level") == "error":
                found.append("log: " + p["entry"].get("text", "") + " " + p["entry"].get("url", ""))
        return found


def start_app(data: str, exe: str | None = None) -> subprocess.Popen:
    env = dict(os.environ, BURNIT_DATA_DIR=data,
               WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=f"--remote-debugging-port={PORT}",
               QTWEBENGINE_REMOTE_DEBUGGING=str(PORT))
    if sys.platform.startswith("linux"):
        env.setdefault("PYWEBVIEW_GUI", "qt")
        env["QTWEBENGINE_CHROMIUM_FLAGS"] = "--no-sandbox --remote-allow-origins=*"
        if not env.get("DISPLAY"):
            env["QT_QPA_PLATFORM"] = "offscreen"
    cmd = [exe, "--demo"] if exe else [sys.executable, "main.py", "--demo"]
    return subprocess.Popen(cmd, cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=os.name == "posix")


def stop_app(proc: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)  # the browser helper processes too
        else:
            proc.terminate()
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        pass


def find_page(proc: subprocess.Popen) -> str:
    for _ in range(120):
        if proc.poll() is not None:
            raise SystemExit("The app closed straight away. Try running: python main.py --debug")
        try:
            targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=1))
            for t in targets:
                if t.get("type") == "page" and "index.html" in t.get("url", ""):
                    return t["webSocketDebuggerUrl"]
        except OSError:
            pass
        time.sleep(0.5)
    raise SystemExit("The window never showed up.")


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", help="drive a built app (dist/BurnIT/BurnIT) instead of main.py")
    args = parser.parse_args()
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as data:
        proc = start_app(data, args.exe)
        try:
            page = Page(find_page(proc))
            page.wait("document.documentElement.getAttribute('data-backend') === 'pywebview'", 30)
            print("Connected to Python through pywebview, version", page.js("pywebview.state.app && pywebview.state.app.version"))

            page.wait_text("Welcome to BurnIT")
            page.wait_text("All set", 60)
            page.click_button("Continue to library")
            page.wait_text("Previously burnt")
            print("  setup and library")

            page.click("[data-nav=burn]")
            for link in ("https://www.youtube.com/watch?v=abc123", "https://youtu.be/xyz789", "https://youtu.be/private1"):
                page.add_link(link)
            name = 'It\'s a "test" \\ mix <i>x</i>'
            page.js(f"(() => {{ const i = document.querySelector('#disc-name'); i.value = {json.dumps(name)};"
                    " i.dispatchEvent(new Event('change', {bubbles: true})); })()")
            page.wait("(document.body.innerText.match(/Ready/g) || []).length >= 2", 60)
            print("  links added and downloaded")

            page.click("[data-action=burn]")
            page.wait_text("didn’t download", 15)
            page.click("[data-action=burnWithout]")
            page.wait_text("Pop in a blank CD-R", 30)  # the demo drive starts with a music CD in it
            page.click("[data-action=continueBurn]")
            page.wait_text("Laser on", 60)
            page.wait_text("is ready", 90)
            heading = page.js("document.querySelector('h1').textContent")
            if heading != f"{name} is ready":
                problems.append(f"the disc name came back changed: {heading!r}")
            print("  burned and saved")

            saved = json.loads((Path(data) / "demo" / "library.json").read_text(encoding="utf-8"))
            audio = page.js("fetch(pywebview.state.app.media + '/clip/' + pywebview.state.app.disc.tracks[0].key)"
                            ".then(r => r.status + ' ' + r.headers.get('content-type'))")
            if not str(audio).startswith("200 audio/wav"):
                problems.append(f"the window couldn't fetch a preview clip ({audio})")
            if saved[0]["name"] != name:
                problems.append("the new disc isn't first in library.json")
            problems += page.errors()
        except Exception as e:
            problems.append(f"stopped: {e}")
        finally:
            stop_app(proc)

    if problems:
        print("\nProblems:")
        for item in problems:
            print(" -", item)
        return 1
    print("\nThe real window works.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
