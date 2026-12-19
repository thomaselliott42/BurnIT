"""Putting BurnIT together: settings, library, audio cache, engines, the local server and the controller.

main.py uses this to open the window; the tests use it to get the same app without one.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import paths
from .audio import Ffmpeg
from .awake import KeepAwake
from .cache import AudioCache
from .controller import Controller
from .engines import Engines
from .library import Library
from .server import AppServer
from .settings import Settings


@dataclass
class App:
    controller: Controller
    server: AppServer
    settings: Settings
    library: Library
    cache: AudioCache
    engines: Engines
    data: Path


def real_engines(data: Path, ffmpeg: Ffmpeg) -> Engines:
    from .engines.burners import system_burner, system_reader
    from .engines.tools import ToolManager
    from .engines.ytdlp import YtDlp

    burner = system_burner()
    reader = system_reader()
    tools = ToolManager(data / "tools", burner, reader, ffmpeg)
    ytdlp = YtDlp(tools, ffmpeg, data / "audio" / "work")
    return Engines(resolver=ytdlp, downloader=ytdlp, burner=burner, reader=reader, tools=tools)


def create(data: Path | None = None, demo: bool = False, pace: float = 1.0, ui_dir: Path | None = None) -> App:
    data = Path(data) if data else paths.data_dir() / ("demo" if demo else "")
    data.mkdir(parents=True, exist_ok=True)
    settings = Settings(data / "settings.json")
    library = Library(data / "library.json")
    ffmpeg = Ffmpeg()
    cache = AudioCache(data / "audio")
    if demo:
        from .engines.demo import demo_engines, seed_library

        engines = demo_engines(settings, ffmpeg, pace)
        seed_library(library)
    else:
        engines = real_engines(data, ffmpeg)
    server = AppServer(ui_dir or paths.resource_dir() / "ui", cache, ffmpeg)
    server.start()
    controller = Controller(engines, settings, library, cache, ffmpeg, data_dir=data, media_base=server.media_base,
                            keep_awake=None if demo else KeepAwake())  # the demo burns nothing
    server.covers = controller.cover_path
    return App(controller, server, settings, library, cache, engines, data)
