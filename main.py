"""Start BurnIT.

    python main.py            open the app
    python main.py --demo     try it with a pretend engine: no YouTube, no burner needed
    python main.py --debug    with the browser developer tools available (right-click > Inspect)
"""

from __future__ import annotations

import argparse
import logging
import sys

import webview

from burnit import APP_NAME, __version__, paths
from burnit.api import Api
from burnit.app import create
from burnit.publisher import StatePublisher


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{APP_NAME}: turn YouTube links into audio CDs")
    parser.add_argument("--demo", action="store_true", help="pretend engine: nothing is downloaded or burned")
    parser.add_argument("--debug", action="store_true", help="enable the developer tools")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.WARNING)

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


if __name__ == "__main__":
    main()
