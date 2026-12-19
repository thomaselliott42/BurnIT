"""Start BurnIT.

    python main.py            open the app
    python main.py --demo     try it with a pretend engine: no YouTube, no burner needed
    python main.py --debug    with the browser developer tools available (right-click > Inspect)
"""

from __future__ import annotations

import argparse
import logging
import sys
import threading
from logging.handlers import RotatingFileHandler

import webview
from webview.dom import DOMEventHandler

from burnit import APP_NAME, __version__, paths
from burnit.api import Api
from burnit.app import create
from burnit.drops import dropped_paths
from burnit.drops import install as install_drops
from burnit.instance import InstanceLock
from burnit.publisher import StatePublisher


ALREADY_OPEN = """<!DOCTYPE html><html><body style="margin:0;height:100vh;display:flex;align-items:center;
justify-content:center;background:#EEF0F7;color:#161827;font:15px/1.5 -apple-system,'Segoe UI',sans-serif;
text-align:center;padding:24px;box-sizing:border-box"><div><h1 style="font-size:20px;margin:0 0 8px">
BurnIT is already open</h1><p style="margin:0;color:#5B6070">Look for its window. Only one can run at a time,
so two never overwrite each other’s library.</p></div></body></html>"""


def start_log(debug: bool) -> None:
    """Problems go to logs/burnit.log in BurnIT's folder too: a built app has nowhere to print them."""
    handlers: list[logging.Handler] = [logging.StreamHandler()] if sys.stderr else []
    try:
        folder = paths.data_dir() / "logs"
        folder.mkdir(exist_ok=True)
        handlers.append(RotatingFileHandler(folder / "burnit.log", maxBytes=1_000_000, backupCount=1, encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(level=logging.DEBUG if debug else logging.WARNING, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    def crashed(args) -> None:  # a background task that stopped with an error nobody caught
        if args.exc_type is not SystemExit:
            logging.getLogger("burnit").error("%s stopped", getattr(args.thread, "name", "A task"),
                                              exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    def stopped(*info) -> None:
        if issubclass(info[0], KeyboardInterrupt):  # Ctrl+C in a terminal
            return sys.__excepthook__(*info)
        logging.getLogger("burnit").critical("BurnIT stopped", exc_info=info)

    threading.excepthook = crashed
    sys.excepthook = stopped


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{APP_NAME}: turn YouTube links into audio CDs")
    parser.add_argument("--demo", action="store_true", help="pretend engine: nothing is downloaded or burned")
    parser.add_argument("--debug", action="store_true", help="enable the developer tools")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args = parser.parse_args()
    start_log(args.debug)

    # One BurnIT at a time: two would overwrite each other's library.
    lock = InstanceLock(paths.data_dir() / ("demo" if args.demo else ""))
    if not lock.acquire():
        webview.create_window(APP_NAME, html=ALREADY_OPEN, width=440, height=240, resizable=False,
                              background_color="#EEF0F7")
        webview.start()
        return

    app = create(demo=args.demo)
    controller = app.controller
    api = Api(controller)

    window = webview.create_window(
        APP_NAME + (" (demo)" if args.demo else ""),
        # Our own little server on 127.0.0.1 serves the page and the audio. The #app mark tells
        # the page it's inside the app, so it never falls back to the browser preview.
        url=f"{app.server.url}/index.html#app",
        js_api=api,
        width=1280,
        height=860,
        min_size=(960, 680),
        background_color="#EEF0F7",
    )
    api._attach(window)

    # Python -> window: the whole state goes into pywebview's shared state as "app".
    def push(snapshot: dict) -> None:
        # pywebview queues anything set before the page has loaded and replays it on every
        # later load, which would bring back old screens. So wait for the page instead, then
        # send what's current by then.
        if not window.events.loaded.is_set():
            window.events.loaded.wait()
            snapshot = controller.snapshot()
        # The library goes on its own. pywebview only sends a value that has changed, so a big
        # library isn't sent again with every bit of download progress. bridge.js joins them.
        window.state.library = snapshot.pop("library")
        window.state.app = snapshot

    # Music files dropped on the window. Only Python can see where a dropped file lives, so
    # pywebview hands it the drop with each file's full path; the page itself ignores them.
    drops = install_drops()

    def dropped(event: dict) -> None:
        paths, unknown = dropped_paths(event, drops)
        if paths:
            controller.add_files(paths, dropped=True)
        elif unknown:
            controller.tell("BurnIT couldn’t tell where those files are. Click Add files to pick them instead.", "error")

    def listen_for_drops() -> None:
        try:
            window.dom.document.events.drop += DOMEventHandler(dropped, prevent_default=True)
        except Exception:  # dropping files won't work, but everything else does
            logging.getLogger(__name__).warning("Couldn't listen for dropped files", exc_info=True)

    window.events.loaded += listen_for_drops  # on every load: a reloaded page starts with no listeners

    # Minimised: nobody can see it. Some web views (WebView2) don't tell the page, so say so here.
    def minimized(flag: bool) -> None:
        controller.set_visible(not flag)
        try:
            window.evaluate_js(f"window.dispatchEvent(new CustomEvent('burnit:minimized', {{detail: {str(flag).lower()}}}))")
        except Exception:
            pass

    window.events.minimized += lambda: minimized(True)
    window.events.restored += lambda: minimized(False)

    publisher = StatePublisher(push)
    controller.set_publisher(publisher.publish)
    # Closing mid-burn is refused once, with a warning (it would ruin the disc); see request_close.
    window.events.closing += controller.request_close

    # A Linux build carries Qt's web view with it; from source, pywebview picks what's installed.
    gui = "qt" if sys.platform.startswith("linux") and paths.is_frozen() else None
    icon = paths.resource_dir() / "packaging" / "icon-512.png"  # the window icon on Linux
    webview.start(debug=args.debug, gui=gui, icon=str(icon) if icon.is_file() else None)
    # The window is gone. If that stopped a burn, let the burner be stopped properly rather
    # than left running when this process ends.
    controller.shutdown()
    controller.wait_for_burn()
    app.server.stop()
    lock.release()


if __name__ == "__main__":
    main()
