"""The things the app keeps track of: tracks and the disc being built."""

from __future__ import annotations

import itertools
import uuid
from dataclasses import asdict, dataclass, field

# Track statuses, in the order a track normally moves through them.
RESOLVING = "resolving"      # reading the link: title, channel, length
QUEUED = "queued"            # waiting for a download (or for its turn to be copied off a CD)
DOWNLOADING = "downloading"  # audio coming down
RIPPING = "ripping"          # being copied off the CD in the drive
READY = "ready"              # audio is here, ready to burn
SAVED = "saved"              # from the library: known, but its audio only downloads when you burn
ERROR = "error"              # something went wrong; error_kind says what

BUSY = (RESOLVING, QUEUED, DOWNLOADING, RIPPING)

PALETTE_SIZE = 8  # number of track colours the UI cycles through

_ids = itertools.count(1)


def new_id(prefix: str = "t") -> str:
    return f"{prefix}{next(_ids)}"


@dataclass
class Track:
    id: str
    url: str                # the YouTube link, or "" for a track copied off a CD or from a file
    title: str = ""
    artist: str = ""
    duration: float = 0.0   # seconds; 0 until the link has been read
    status: str = RESOLVING
    progress: float = 0.0   # 0..1 while downloading or copying
    error_kind: str = ""    # private | region | network | unavailable | engine | disc
    error: str = ""         # plain-language message for the screen
    color: int = 0          # palette slot, kept when tracks move around
    key: str = ""           # name of its audio in the cache: the video id, cd-<disc>-<nn> or f-<hash>
    source: str = "youtube" # youtube | disc | file
    disc_track: int = 0     # its number on the CD it's copied from (source == "disc"), or in a disc image's .cue (source == "file")
    path: str = ""          # the music file on this computer it's copied from (source == "file")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Disc:
    name: str = "Untitled mix"
    mode: str = "audio"     # audio | mp3
    tracks: list[Track] = field(default_factory=list)
    origin: dict | None = None  # set when the tracks were read off a CD: {"drive": ..., "matched": ...}
    # Its id in the library once it's saved there or burned (a disc opened from the library takes
    # that one's), and the seed its cover's collage is drawn from.
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    # A picture of the person's own as its cover, in place of its songs' pictures: which one
    # (it changes with each picked, so the window shows the new one), or "" for none.
    cover: str = ""
