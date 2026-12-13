"""A disc saved as a CUE/BIN image: one .bin of raw CD audio and a .cue that lists its tracks.

The .bin is 2352-byte sectors of 16-bit little-endian stereo at 44.1 kHz (75 sectors a second),
the tracks one after another with 2 seconds of silence between them, as burning leaves them.
The .cue names the .bin, and gives each track's title, performer and where it starts:
INDEX 00 where the silence before it begins, INDEX 01 where its music does. The first track
has no silence in front of it in the file: every CD has those 2 seconds anyway.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .audio import SECTOR

SECTORS_PER_SECOND = 75
GAP_SECTORS = 2 * SECTORS_PER_SECOND
MAX_TRACKS = 99  # a CUE sheet numbers tracks 01 to 99
TEXT_LIMIT = 80  # the longest TITLE or PERFORMER a CUE sheet allows


@dataclass
class ImageTrack:
    title: str
    performer: str
    start: int  # the sector where the music starts (INDEX 01)
    gap: int | None = None  # the sector where the silence before it starts (INDEX 00); None for track 1


def cue_time(sectors: int) -> str:
    """mm:ss:ff, with ff the sector within the second."""
    seconds, frames = divmod(sectors, SECTORS_PER_SECOND)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02d}:{seconds:02d}:{frames:02d}"


def cue_text(text: str) -> str:
    """Fit text in a quoted CUE field: no double quotes (a CUE sheet can't escape them), no line
    breaks, at most 80 characters."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", (text or "").replace('"', "'"))
    return " ".join(text.split())[:TEXT_LIMIT].strip()


def disc_performer(performers: list[str]) -> str:
    """Who the whole disc is by: the one artist on every track, otherwise Various Artists."""
    named = {p.strip() for p in performers if p and p.strip()}
    if not named:
        return ""
    return named.pop() if len(named) == 1 else "Various Artists"


def cue_sheet(bin_name: str, title: str, performer: str, tracks: list[ImageTrack]) -> str:
    lines = [f'TITLE "{cue_text(title)}"', f'PERFORMER "{cue_text(performer)}"', f'FILE "{bin_name}" BINARY']
    for n, t in enumerate(tracks, 1):
        lines += [f"  TRACK {n:02d} AUDIO", f'    TITLE "{cue_text(t.title)}"', f'    PERFORMER "{cue_text(t.performer)}"']
        if t.gap is not None:
            lines.append(f"    INDEX 00 {cue_time(t.gap)}")
        lines.append(f"    INDEX 01 {cue_time(t.start)}")
    return "\r\n".join(lines) + "\r\n"


def cue_bytes(text: str) -> bytes:
    """Plain ASCII when it can be (what every program reads); otherwise UTF-8 with a byte-order
    mark, which tells the programs that read Unicode CUE sheets which it is."""
    try:
        return text.encode("ascii")
    except UnicodeEncodeError:
        return text.encode("utf-8-sig")


def write_gap(out: BinaryIO) -> int:
    """The 2 seconds of silence between two tracks. Returns the sectors written."""
    out.write(bytes(GAP_SECTORS * SECTOR))
    return GAP_SECTORS


def append_audio(out: BinaryIO, raw: Path) -> int:
    """Copy one track's raw CD audio (whole sectors, see pad_to_sector) into the image.
    Returns the sectors written."""
    size = 0
    with open(raw, "rb") as f:
        while chunk := f.read(1 << 20):
            out.write(chunk)
            size += len(chunk)
    if size % SECTOR:  # not whole sectors after all: finish the last one with silence
        out.write(bytes(SECTOR - size % SECTOR))
        size += SECTOR - size % SECTOR
    return size // SECTOR
