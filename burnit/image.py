"""Disc images as CUE/BIN: one .bin of raw CD audio and a .cue that lists its tracks. BurnIT
saves a disc as one, and reads one in (read_cue), so its tracks can be burned like any others.

The .bin is 2352-byte sectors of 16-bit little-endian stereo at 44.1 kHz (75 sectors a second),
the tracks one after another with 2 seconds of silence between them, as burning leaves them.
The .cue names the .bin, and gives each track's title, performer and where it starts:
INDEX 00 where the silence before it begins, INDEX 01 where its music does. The first track
has no silence in front of it in the file: every CD has those 2 seconds anyway.
"""

from __future__ import annotations

import array
import re
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .audio import SECTOR
from .cdtext import disc_performer  # noqa: F401 - the .cue's PERFORMER for the whole disc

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


# ---------------------------------------------------------------------- reading a CUE sheet

RAW_TYPES = ("BINARY", "MOTOROLA")  # raw CD audio: little-endian, or big-endian (byte-swapped)
CUE_LIMIT = 1 << 20  # a CUE sheet is a few kilobytes: anything bigger isn't one


@dataclass
class CueTrack:
    number: int
    kind: str  # AUDIO, or a data track's mode (MODE1/2352...)
    title: str = ""
    performer: str = ""
    file: Path | None = None
    file_type: str = "BINARY"  # BINARY | MOTOROLA | WAVE | MP3 | AIFF ...
    index0: int | None = None  # sectors into its file where the gap before it starts
    index1: int | None = None  # ...and where its music starts
    end: int | None = None  # where it ends, in sectors: the next track's start in the same file, or None for the end


@dataclass
class CueSheet:
    path: Path
    title: str
    performer: str
    tracks: list[CueTrack]

    def audio(self) -> list[CueTrack]:
        return [t for t in self.tracks if t.kind == "AUDIO"]

    def files(self) -> list[Path]:
        seen: list[Path] = []
        for t in self.tracks:
            if t.file is not None and t.file not in seen:
                seen.append(t.file)
        return seen


def cue_frames(text: str) -> int:
    """mm:ss:ff -> sectors."""
    m = re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2})", text.strip())
    if not m:
        raise ValueError(text)
    return (int(m.group(1)) * 60 + int(m.group(2))) * SECTORS_PER_SECOND + int(m.group(3))


def cue_words(line: str) -> list[str]:
    """A CUE line's words, with "quoted strings" kept whole."""
    return [a if a else b for a, b in re.findall(r'"([^"]*)"|(\S+)', line)]


def find_beside(cue: Path, name: str, only: bool) -> Path:
    """The file a CUE sheet names, next to it. Capitals needn't match, and a sheet that names a
    single file which has been renamed still finds the .bin with the sheet's own name."""
    folder = cue.parent
    base = re.split(r"[\\/]", name)[-1]  # a sheet made on another computer may name a whole path
    try:
        here = [p for p in folder.iterdir() if p.is_file()]
    except OSError:
        here = []
    # Its name as it's spelled on disk, which macOS and Windows don't make it match
    match = next((p for p in here if p.name == base), None) or next(
        (p for p in here if p.name.lower() == base.lower()), None)
    if match is None and (folder / base).is_file():
        match = folder / base
    if match is None and only:
        match = next((p for p in here if p.stem.lower() == cue.stem.lower() and p.suffix.lower() in (".bin", ".img")), None)
    if match is None:
        raise ValueError(f"“{base}”, which “{cue.name}” plays from, isn’t next to it.")
    return match


def read_cue(cue: Path) -> CueSheet:
    """The tracks of a CUE sheet, with where each one's music is. Raises ValueError, saying in
    plain words what's wrong, for a sheet BurnIT can't use."""
    raw = cue.read_bytes()
    if len(raw) > CUE_LIMIT:
        raise ValueError(f"“{cue.name}” is too big to be a CUE sheet.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")  # the older programs that make them write Windows text
    title = performer = ""
    named: list[tuple[str, str]] = []  # (file name, type), as the sheet gives them
    tracks: list[CueTrack] = []
    # Which of the named files each track's music is in: the one in effect at its INDEX 01. A sheet
    # ripped as a file per track, with each gap on the end of the file before (EAC's "noncompliant"
    # layout), names a track in one file and starts its music in the next.
    in_file: list[int] = []
    gap_in: list[int] = []  # ...and the file its INDEX 00 is in
    file_index = -1
    for line in text.splitlines():
        words = cue_words(line)
        if not words:
            continue
        command, args = words[0].upper(), words[1:]
        if command == "FILE" and args:
            named.append((args[0], (args[1] if len(args) > 1 else "BINARY").upper()))
            file_index = len(named) - 1
        elif command == "TRACK" and len(args) >= 2 and args[0].isdigit():
            if file_index < 0:
                raise ValueError(f"“{cue.name}” names a track before the file it’s in.")
            tracks.append(CueTrack(number=int(args[0]), kind=args[1].upper(), file_type=named[file_index][1]))
            in_file.append(file_index)
            gap_in.append(file_index)
        elif command in ("TITLE", "PERFORMER") and args:
            value = " ".join(" ".join(args).split())[:120]
            target = tracks[-1] if tracks else None
            if command == "TITLE":
                if target:
                    target.title = value
                else:
                    title = value
            elif target:
                target.performer = value
            else:
                performer = value
        elif command == "INDEX" and len(args) >= 2 and tracks:
            try:
                number, at = int(args[0]), cue_frames(args[1])
            except ValueError:
                raise ValueError(f"“{cue.name}” has an index BurnIT can’t read: {line.strip()[:60]}") from None
            if number == 0:
                tracks[-1].index0 = at
                gap_in[-1] = file_index
            elif number == 1:
                tracks[-1].index1 = at
                in_file[-1] = file_index
                tracks[-1].file_type = named[file_index][1]
    if not tracks:
        raise ValueError(f"There are no tracks in “{cue.name}”.")
    files = [find_beside(cue, name, len(named) == 1) for name, _kind in named]
    for t, index, gap in zip(tracks, in_file, gap_in):
        t.file = files[index]
        if t.index1 is None:
            raise ValueError(f"Track {t.number} in “{cue.name}” doesn’t say where it starts.")
        if gap != index:
            t.index0 = None  # its gap is on the end of the file before: that track runs to its end
    for t, after in zip(tracks, tracks[1:] + [None]):
        if after is None or after.file != t.file:
            continue
        if after.index0 is None:
            t.end = after.index1
            continue
        quiet = (silent(t.file, after.index0, after.index1) if t.file_type in RAW_TYPES
                 else silent_wav(t.file, after.index0, after.index1))
        # Music in the gap (a live album, say), or a gap that can't be checked without decoding
        # it: it stays, on the end of this track, so nothing is lost.
        t.end = after.index0 if quiet else after.index1
    return CueSheet(cue, title, performer, tracks)


def silent(path: Path, start: int, end: int) -> bool:
    """Whether a stretch of raw CD audio is all silence (what a CD's 2-second gaps hold)."""
    if end <= start:
        return True
    try:
        with open(path, "rb") as f:
            f.seek(start * SECTOR)
            return not any(f.read((end - start) * SECTOR))
    except OSError:
        return True


def silent_wav(path: Path, start: int, end: int) -> bool | None:
    """Whether a stretch of a plain (PCM) WAV file is all silence; None for any other kind of
    file (FLAC, MP3...), which would have to be decoded to tell."""
    if end <= start:
        return True
    try:
        with wave.open(str(path), "rb") as w:
            per_sector = w.getframerate() / SECTORS_PER_SECOND
            w.setpos(min(w.getnframes(), int(start * per_sector)))
            data = w.readframes(int((end - start) * per_sector))
            quiet = 128 if w.getsampwidth() == 1 else 0  # 8-bit WAV is unsigned: silence is 128
    except (wave.Error, OSError, EOFError):
        return None
    return all(b == quiet for b in data) if quiet else not any(data)


def track_seconds(track: CueTrack, file_seconds: float | None = None) -> float:
    """How long a track is. The last one in a file runs to its end: give the file's length,
    unless it's raw audio, whose length is its size."""
    start = track.index1 or 0
    if track.end is not None:
        return max(0.0, (track.end - start) / SECTORS_PER_SECOND)
    if track.file_type in RAW_TYPES:
        try:
            size = track.file.stat().st_size
        except OSError:
            return 0.0
        return max(0.0, (size - start * SECTOR) / (SECTOR * SECTORS_PER_SECOND))
    return max(0.0, (file_seconds or 0.0) - start / SECTORS_PER_SECOND)


def extract(track: CueTrack, dest: Path, ffmpeg) -> None:
    """One track of an image as a WAV file, for copying in like any other music file."""
    start = (track.index1 or 0)
    if track.file_type not in RAW_TYPES:  # a WAV, MP3 or AIFF the sheet plays from: ffmpeg cuts it
        args = ["-y", "-ss", f"{start / SECTORS_PER_SECOND:.6f}", "-i", str(track.file)]
        if track.end is not None:
            args += ["-t", f"{(track.end - start) / SECTORS_PER_SECOND:.6f}"]
        ffmpeg.run(args + ["-map", "0:a:0", "-vn", "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(dest)])
        return
    with open(track.file, "rb") as f, wave.open(str(dest), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        f.seek(start * SECTOR)
        left = None if track.end is None else (track.end - start) * SECTOR
        while left is None or left > 0:
            chunk = f.read(1 << 20 if left is None else min(1 << 20, left))
            if not chunk:
                break
            if left is not None:
                left -= len(chunk)
            chunk = chunk[:len(chunk) - len(chunk) % 4]  # whole stereo samples
            if track.file_type == "MOTOROLA":  # big-endian samples: turned round for WAV
                samples = array.array("h", chunk)
                samples.byteswap()
                chunk = samples.tobytes()
            w.writeframes(chunk)


# ---------------------------------------------------------------------- burning an .iso as it is

IMAGE_FILES = frozenset({".iso"})
DATA_SECTOR = 2048  # a data CD holds 2048 bytes of the image in each sector, 75 sectors a second
BIGGEST_CD = 99 * 60  # seconds: the longest CD-Rs made, 99 minutes (about 870 MB of data)


def iso_problem(path: Path) -> str:
    """Why a file isn't a disc image BurnIT can burn as it is, in plain words, or "" if it is one:
    ISO 9660 (or UDF) in whole 2048-byte sectors."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            f.seek(16 * DATA_SECTOR)  # where an ISO 9660 or UDF image says what it is
            head = f.read(6)
    except OSError:
        return f"BurnIT couldn’t open “{path.name}”."
    if head[1:6] not in (b"CD001", b"BEA01") or size % DATA_SECTOR:
        return f"“{path.name}” isn’t a disc image BurnIT can burn. It takes .iso files made for a CD."
    return ""


def image_seconds(size: int) -> float:
    """How much of a CD an image of this many bytes takes, in the minutes CDs are sold by."""
    return size / DATA_SECTOR / SECTORS_PER_SECOND


def megabytes(size: float) -> str:
    """As CD-Rs are labelled: 80 minutes is "700 MB"."""
    return f"{max(1, round(size / (1 << 20)))} MB"
