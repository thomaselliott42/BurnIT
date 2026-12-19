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
      verify                       -> the disc burned but doesn't read back properly: burn another, slower
      unchecked                    -> the disc couldn't be checked after burning (the message says why)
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
    maker: str = ""          # who made the blank disc in it, where the system says (wodim -atip does)
    capacity: float | None = None  # seconds of audio the blank disc in it holds, read from the disc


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

    def artwork(self, info: TrackInfo, dest: Path) -> bool:
        """The song's picture (a YouTube video's thumbnail) as a square JPEG at dest (see
        Ffmpeg.square_picture). False if it hasn't got one, or it couldn't be fetched."""


class Burner(Protocol):
    audio_format: str  # what each audio track should be converted to: wav | aiff | raw
    # True where the burning tool reads the disc back itself when burn() is asked to verify
    # (macOS's drutil). Elsewhere the reader's check() does it, after burn() and before ejecting.
    verifies_itself: bool

    def available(self) -> tuple[bool, str]:
        """Whether this computer can burn, and if not, what to install."""

    def drives(self) -> list[Drive]: ...

    def close_tray(self, drive_id: str) -> None: ...

    def eject(self, drive_id: str) -> None: ...

    def erase(self, drive_id: str, progress: ProgressFn, cancel: threading.Event, log: LogFn | None = None) -> None:
        """Quick-erase a CD-RW."""

    def cd_text(self) -> tuple[bool, str]:
        """Whether burn(cd_text=True) writes each track's name and artist onto an audio CD
        (CD-Text), and if not, why not, in plain words."""

    def burn(self, drive_id: str, items: list[BurnItem], mode: str, speed: str, verify: bool,
             eject: bool, label: str, progress: ProgressFn, cancel: threading.Event, log: LogFn | None = None,
             cd_text: bool = False) -> None:
        """Write the tracks (audio) or files (mp3) to the disc. progress(0..1) for the whole job.
        mode "iso": items is one disc image (an .iso), written to the disc as it is.

        label is the disc's name. With cd_text, an audio CD also gets the disc's and each item's
        title and artist as CD-Text, where cd_text() says this burner can.
        log gets the command run and every line the burning tool prints (or, where there are no
        lines, as with IMAPI2, its progress about once a second), for the burn log."""


class DiscReader(Protocol):
    def available(self) -> tuple[bool, str]: ...

    def read(self, drive_id: str) -> list[DiscTrack]:
        """The audio tracks on the CD in the drive."""

    def extract(self, drive_id: str, track: DiscTrack, workdir: Path, progress: ProgressFn,
                cancel: threading.Event) -> Path:
        """Copy one track off the CD. Returns a file ffmpeg can read."""

    def check(self, drive_id: str, expected: list[float], files: list[tuple[str, int]], mode: str,
              cancel: threading.Event, log: LogFn | None = None) -> None:
        """Read a disc that was just burned back, in about a minute at most.

        Audio: the tracks' number and lengths (expected, in seconds) must match, allowing for
        the 2-second gaps, and a few seconds at the start, middle and end of each must read.
        MP3: every file (name, size in bytes) must be there at its size.
        Raises EngineError("verify") if the disc doesn't read back properly, and
        EngineError("unchecked") if this computer can't check it (saying why)."""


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
