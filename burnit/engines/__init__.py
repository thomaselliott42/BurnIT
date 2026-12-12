"""The parts that do the real work: reading links, downloading, burning, reading discs and
keeping the tools up to date.

The controller only talks to these through the small interfaces below, so the real
engines (ytdlp.py, burners/) and the demo engine (demo.py) are interchangeable.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol


class EngineError(Exception):
    """A problem the user can do something about.

    `kind` decides which fix the screen offers:
      private, region, unavailable -> remove it or find another copy
      network                      -> retry
      engine                       -> update the download engine, then retry
      disc                         -> put the CD back / clean it, then retry
      burn                         -> try again with a new disc
      setup                        -> something needs installing (the message says what)
    """

    def __init__(self, kind: str, message: str, info: TrackInfo | None = None):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.info = info  # whatever was learnt about the track before it failed, if anything


class Cancelled(Exception):
    """Raised inside a job when the user stops it."""


@dataclass
class TrackInfo:
    url: str
    title: str
    artist: str
    duration: float  # seconds
    key: str = ""    # the video id: names the audio in the cache


@dataclass
class Drive:
    id: str
    name: str
    media: str               # blank | none | used
    rewritable: bool = False  # a CD-RW that could be wiped


@dataclass
class BurnItem:
    track_id: str
    duration: float
    path: Path | None = None  # the converted file for this track
    title: str = ""
    artist: str = ""


@dataclass
class DiscTrack:
    number: int
    duration: float
    title: str = ""
    artist: str = ""
    source: str = ""  # where the reader found it, if it's a file (macOS mounts audio CDs as AIFF files)


ProgressFn = Callable[[float], None]
LogFn = Callable[[str], None]  # one line for the burn log (see burnlog.py)


class Resolver(Protocol):
    def resolve(self, url: str) -> list[TrackInfo]:
        """Read a link without downloading it. A playlist link gives back several tracks."""

    def find_alternative(self, title: str, artist: str, duration: float, exclude: set[str]) -> TrackInfo:
        """Look for another upload of the same song: lyric videos first, never music videos or live sets."""


class Downloader(Protocol):
    def download(self, info: TrackInfo, dest: Path, progress: ProgressFn, cancel: threading.Event) -> dict | None:
        """Download a track into the cache at dest, whose extension becomes the format it is kept in
        (see Ffmpeg.store). Returns its loudness, if measured."""


class Burner(Protocol):
    audio_format: str  # what each audio track should be converted to: wav | aiff | raw

    def available(self) -> tuple[bool, str]:
        """Whether this computer can burn, and if not, what to install."""

    def drives(self) -> list[Drive]: ...

    def close_tray(self, drive_id: str) -> None: ...

    def eject(self, drive_id: str) -> None: ...

    def erase(self, drive_id: str, progress: ProgressFn, cancel: threading.Event, log: LogFn | None = None) -> None:
        """Quick-erase a CD-RW."""

    def burn(self, drive_id: str, items: list[BurnItem], mode: str, speed: str, verify: bool,
             eject: bool, label: str, progress: ProgressFn, cancel: threading.Event, log: LogFn | None = None) -> None:
        """Write the tracks (audio) or files (mp3) to the disc. progress(0..1) for the whole job.

        log gets the command run and every line the burning tool prints (or, where there are no
        lines, as with IMAPI2, its progress about once a second), for the burn log."""


class DiscReader(Protocol):
    def available(self) -> tuple[bool, str]: ...

    def read(self, drive_id: str) -> list[DiscTrack]:
        """The audio tracks on the CD in the drive."""

    def extract(self, drive_id: str, track: DiscTrack, workdir: Path, progress: ProgressFn,
                cancel: threading.Event) -> Path:
        """Copy one track off the CD. Returns a file ffmpeg can read."""


class Tools(Protocol):
    def status(self) -> list[dict]: ...

    def install(self, progress: Callable[[list[dict]], None]) -> None: ...

    def update(self, progress: Callable[[list[dict]], None]) -> bool:
        """Returns True if anything changed."""


@dataclass
class Engines:
    resolver: Resolver
    downloader: Downloader
    burner: Burner
    reader: DiscReader
    tools: Tools
    demo: bool = False
