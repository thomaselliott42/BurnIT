"""Works out what fits on a disc.

Audio CDs are measured in time: what the blank disc in the drive holds, read from the disc
(90- and 99-minute discs included), or before one is in, 74 or 80 minutes from Settings. At
most 99 tracks, and burning track-at-once leaves about 2 seconds between tracks. MP3 CDs are
measured in megabytes, so time depends on the bitrate: what the blank disc in the drive holds
as data, or before one is in, 700 MB.
"""

from __future__ import annotations

from typing import Iterable

from .image import DATA_SECTOR, SECTORS_PER_SECOND
from .models import BUSY, ERROR, READY, SAVED, Track

GAP_SECONDS = 2.0
MAX_AUDIO_TRACKS = 99
MP3_KBPS = 320
MP3_BYTES = 700 * 1024 * 1024
BYTES_PER_SECOND = MP3_KBPS * 1000 / 8


MIN_TRACK_SECONDS = 4.0  # the CD standard's shortest track


def capacity_seconds(mode: str, disc_minutes: int = 80, disc_seconds: float | None = None) -> float:
    """disc_seconds: what the blank disc in the drive holds, when that's known."""
    if mode == "mp3":
        return mp3_bytes(disc_seconds) / BYTES_PER_SECOND
    return disc_seconds if disc_seconds else disc_minutes * 60.0


def mp3_bytes(disc_seconds: float | None = None) -> float:
    """What an MP3 CD holds: the blank disc in the drive, as data, when it said, else 700 MB."""
    return disc_seconds * SECTORS_PER_SECOND * DATA_SECTOR if disc_seconds else MP3_BYTES


def track_length(duration: float, mode: str) -> float:
    """The room a track takes: on an audio CD a track is at least 4 seconds (shorter ones are padded)."""
    return max(duration, MIN_TRACK_SECONDS) if mode == "audio" and duration > 0 else duration


def summarize(tracks: Iterable[Track], mode: str = "audio", disc_minutes: int = 80,
              disc_seconds: float | None = None) -> dict:
    """Lay the tracks out from the centre of the disc outwards.

    Each counted track gets a slot with its start and end in seconds. Tracks with
    an error, or whose length isn't known yet, take no space. disc_seconds is what the
    blank disc in the drive holds, when that's known.
    """
    tracks = list(tracks)
    cap = capacity_seconds(mode, disc_minutes, disc_seconds)
    gap = GAP_SECONDS if mode == "audio" else 0.0
    used = 0.0
    count = 0
    slots = []
    for t in tracks:
        if t.status == ERROR or t.duration <= 0:
            continue
        start, length = used, track_length(t.duration, mode)
        used += length + gap
        count += 1
        fits = used <= cap + 1e-6 and (mode != "audio" or count <= MAX_AUDIO_TRACKS)
        slots.append({"id": t.id, "start": start, "end": start + length, "fits": fits})

    too_many = mode == "audio" and count > MAX_AUDIO_TRACKS
    return {
        "mode": mode,
        "capacity": cap,
        "from_disc": bool(disc_seconds),  # read from the blank disc in the drive
        "used": used,
        "left": cap - used,
        "over": used > cap + 1e-6 or too_many,
        "too_many": too_many,
        "count": count,
        "used_mb": used * BYTES_PER_SECOND / (1024 * 1024),
        "capacity_mb": mp3_bytes(disc_seconds) / (1024 * 1024),
        "ready": sum(1 for t in tracks if t.status == READY),
        "waiting": sum(1 for t in tracks if t.status in BUSY),
        "saved": sum(1 for t in tracks if t.status == SAVED),
        "failed": sum(1 for t in tracks if t.status == ERROR),
        "slots": slots,
    }
