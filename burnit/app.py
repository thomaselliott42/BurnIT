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
    local: Path


def real_engines(local: Path, ffmpeg: Ffmpeg) -> Engines:
    from .engines.burners import system_burner, system_reader
    from .engines.tools import ToolManager
    from .engines.ytdlp import YtDlp

    burner = system_burner()
    reader = system_reader()
    tools = ToolManager(local / "tools", burner, reader, ffmpeg)
    ytdlp = YtDlp(tools, ffmpeg, local / "audio" / "work")
    return Engines(resolver=ytdlp, downloader=ytdlp, burner=burner, reader=reader, tools=tools)


def create(data: Path | None = None, demo: bool = False, pace: float = 1.0, ui_dir: Path | None = None,
           local: Path | None = None) -> App:
    """data: the folder for the library, settings and covers. local: the one for the downloaded
    audio and the tools (see paths.local_dir); data's, unless data is given without it."""
    if data is None:
        data = paths.data_dir() / ("demo" if demo else "")
        local = local or paths.local_dir() / ("demo" if demo else "")
    data, local = Path(data), Path(local or data)
    data.mkdir(parents=True, exist_ok=True)
    local.mkdir(parents=True, exist_ok=True)
    paths.move_local_folders(data, local)  # from where an older BurnIT kept them
    settings = Settings(data / "settings.json")
    library = Library(data / "library.json")
    ffmpeg = Ffmpeg()
    cache = AudioCache(local / "audio")
    if demo:
        from .engines.demo import demo_engines, seed_library

        engines = demo_engines(settings, ffmpeg, pace)
        seed_library(library)
    else:
        engines = real_engines(local, ffmpeg)
    server = AppServer(ui_dir or paths.resource_dir() / "ui", cache, ffmpeg)
    server.start()
    controller = Controller(engines, settings, library, cache, ffmpeg, data_dir=data, media_base=server.media_base,
                            keep_awake=None if demo else KeepAwake())  # the demo burns nothing
    server.covers = controller.cover_path
    return App(controller, server, settings, library, cache, engines, data, local)
