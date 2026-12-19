"""The app's brain: holds the disc being built, runs jobs in the background and tells the window what changed.

Every public method is a command from the window (see api.py). Each one checks that it
makes sense, changes the state, starts any slow work on a background thread and
returns straight away, so the window never freezes. After every change the whole
state is published; the window just redraws from it.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import hashlib
import itertools
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import webbrowser
from dataclasses import asdict
from pathlib import Path
from typing import Callable, NamedTuple
from urllib.parse import urlparse

from . import APP_NAME, __version__, capacity, cdtext, image, insert, storage
from .audio import Ffmpeg, gain_for
from .awake import NoKeepAwake
from .burnlog import BurnLog, describe_drive
from .cache import ART_SIZE, AudioCache, valid_key
from .engines import BurnItem, Cancelled, DiscTrack, Drive, EngineError, Engines, TrackInfo
from .engines.ytdlp import safe_key, video_id
from .models import (BUSY, DOWNLOADING, ERROR, PALETTE_SIZE, QUEUED, READY, RESOLVING, RIPPING, SAVED, Disc,
                     Track, new_id)
from .settings import CHOICES
from .speeds import DriveSpeeds

# Phases: what the window shows because of something Python is doing.
IDLE = "idle"
SETUP = "setup"
BURNING = "burning"
DONE = "done"
NO_DISC = "no_disc"
DOWNLOAD_PROBLEMS = "download_problems"
BURN_FAILED = "burn_failed"

SPEED_FACTOR = {"max": 24, "24": 24, "16": 16, "8": 8}

LASER_STEPS = ("erase", "burn", "finalise")  # burn steps where stopping would spoil the disc
MAX_COPIES = 10  # copies in one go
EVERY_BURNER = "all"  # the Burn screen's "Every burner at once": copies burn side by side
STEP_ORDER = {"erase": 0, "burn": 1, "finalise": 2, "verify": 3, "done": 4}
CLOSE_AGAIN_SECONDS = 10.0  # closing again this soon after the mid-burn warning closes anyway


log = logging.getLogger(__name__)


def looks_like_youtube(url: str) -> bool:
    try:
        parts = urlparse(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return parts.scheme in ("http", "https") and (
        host in ("youtu.be", "youtube.com", "music.youtube.com") or host.endswith(".youtube.com")
    )


def ok(**extra) -> dict:
    return {"ok": True, **extra}


def refuse(message: str) -> dict:
    return {"ok": False, "message": message}


def pcm_seconds(path: Path | None) -> float:
    """The length of a converted CD-audio track, from its size: 176,400 bytes a second (a WAV or
    AIFF header adds a few dozen bytes, nothing that matters here)."""
    try:
        return Path(path).stat().st_size / 176400 if path else 0.0
    except OSError:
        return 0.0


def library_track(t: Track) -> dict:
    """A track as the library keeps it: enough to find its audio again, or download it."""
    return {"url": t.url, "title": t.title, "artist": t.artist, "duration": t.duration, "color": t.color,
            "key": t.key, "source": t.source, **({"path": t.path} if t.path else {}),
            **({"disc_track": t.disc_track} if t.source == "file" and t.disc_track else {})}


def fmt_length(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60}:{seconds % 60:02d}"


def file_name(text: str, limit: int = 60) -> str:
    """Safe on every file system: no slashes, colons, quotes or trailing dots, and never one of
    the names Windows keeps for devices (a disc called “Aux” would be a path to one)."""
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", text or "")
    name = " ".join(text.split())[:limit].strip(" .") or "Track"
    return DEVICE_NAMES.sub(r"\1_\2", name)  # “Aux_”, “aux_.mp3”


DEVICE_NAMES = re.compile(r"(?i)^(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\s*(?:\..*)?)$")


# Music files BurnIT takes from this computer. Videos count too: their soundtrack is used.
MUSIC_FILES = frozenset({
    ".mp3", ".m4a", ".m4b", ".aac", ".flac", ".wav", ".wave", ".aif", ".aiff", ".aifc", ".ogg", ".oga",
    ".opus", ".wma", ".ape", ".wv", ".mka", ".caf", ".alac", ".webm", ".mp4", ".m4v", ".mov", ".mkv",
})
COVER_SIZE = 1200  # a disc's own cover, across: as big as the window draws a cover to save or print
# Pictures of an album's cover that sit with its music, by name (cover.jpg, folder.png...), best first
FOLDER_ART = ("cover", "folder", "front", "album", "albumart")
PICTURES = (".jpg", ".jpeg", ".png")
CUE_SHEETS = frozenset({".cue"})  # disc images: their tracks are added, cut from the .bin they name
MAX_FILES = 300  # in one go: far more than a disc holds
MAX_LOOKED_AT = 20000  # files and folders looked through for them, so a drop of a whole drive stops soon


class Picked(NamedTuple):
    found: list[Path]       # the music files, in order
    skipped: list[str]      # names of what was dropped but isn't music
    unreadable: list[str]   # names of what couldn't be opened
    too_big: bool           # stopped looking: there was too much to look through


def natural_order(name: str) -> list:
    """"2 Song" before "10 Song", as a file browser lists them."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def music_files(paths: list[str]) -> Picked:
    """The music among dropped or chosen paths, with folders opened up (in name order).

    Hidden files, such as the ._ copies macOS leaves on USB sticks, are passed over without a
    word, and so are the pictures and playlists that sit in album folders."""
    picked = Picked([], [], [], False)
    seen: set[str] = set()
    looked = 0
    system = {str(Path.home() / "Library")}  # the Mac's settings and caches: never anyone's music

    def take(path: Path) -> None:
        where = os.path.normcase(os.path.realpath(path))
        if where not in seen and len(picked.found) < MAX_FILES:
            seen.add(where)
            picked.found.append(path)

    for raw in paths:
        if len(picked.found) >= MAX_FILES or looked >= MAX_LOOKED_AT:
            break
        path = Path(str(raw)).expanduser()
        if not path.is_absolute():
            continue  # only real paths, from the system's own drop or file picker
        if path.name.startswith("."):
            continue
        try:
            folder = path.is_dir()
        except (OSError, ValueError):
            picked.unreadable.append(path.name)
            continue
        if folder:
            for here, dirs, files in os.walk(path):
                looked += len(dirs) + len(files)
                dirs[:] = sorted((d for d in dirs if not d.startswith(".") and os.path.join(here, d) not in system),
                                 key=natural_order)
                for name in sorted(files, key=natural_order):
                    if not name.startswith(".") and Path(name).suffix.lower() in MUSIC_FILES | CUE_SHEETS:
                        take(Path(here) / name)
                if len(picked.found) >= MAX_FILES or looked >= MAX_LOOKED_AT:
                    break
        elif path.suffix.lower() in MUSIC_FILES | CUE_SHEETS:
            take(path)  # one that can't be opened is found out when its key is made
        else:
            picked.skipped.append(path.name)
    return picked._replace(too_big=looked >= MAX_LOOKED_AT)


def file_key(path: Path) -> str:
    """Names a file's audio in the cache. The same file reached another way (a shortcut, other
    capitals) gets the same name; a changed file gets a new one, so it's copied in again."""
    st = path.stat()
    where = f"{st.st_dev}:{st.st_ino}" if st.st_ino else os.path.normcase(os.path.realpath(path))
    sig = f"{where}|{st.st_size}|{st.st_mtime_ns}"
    return "f-" + hashlib.sha1(sig.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def image_key(sheet: image.CueSheet, number: int) -> str:
    """Names a disc image's track in the cache: a changed .cue or .bin gets new names."""
    sig = "|".join(file_key(p) for p in [sheet.path, *sheet.files()])
    return "f-" + hashlib.sha1(sig.encode("utf-8", "surrogateescape")).hexdigest()[:14] + f"t{number:02d}"


def is_cue(path: str) -> bool:
    return Path(path).suffix.lower() in CUE_SHEETS


def is_file(path: str) -> bool:
    """Whether a file is there, where some Pythons would raise instead (a folder it may not read)."""
    try:
        return bool(path) and Path(path).is_file()
    except (OSError, ValueError):
        return False


def title_from_file(path: Path) -> str:
    """A name for a song with no title tag: its file name, without a leading track number."""
    name = path.stem.replace("_", " ")
    name = re.sub(r"^(?:\d{1,3}\s*[-.)]\s*|0\d\s+)", "", name)  # "01 - ", "3. ", "07 "
    return " ".join(name.split())[:120] or path.stem[:120] or "Track"


def missing_file(path: str) -> str:
    what = f"“{Path(path).name}”" if path else "The file this came from"
    return f"{what} isn’t where it was on this computer any more. Put it back and retry, or remove this track."


def disc_fingerprint(tracks: list[DiscTrack]) -> str:
    """Names a CD by its track lengths, so its tracks keep the same cache keys next time."""
    sig = ",".join(f"{t.number}:{round(t.duration)}" for t in tracks)
    return hashlib.sha1(sig.encode()).hexdigest()[:8]


class Controller:
    MAX_PARALLEL_DOWNLOADS = 2

    def __init__(self, engines: Engines, settings, library, cache: AudioCache, ffmpeg: Ffmpeg,
                 data_dir: Path | None = None, media_base: str = "", keep_awake=None):
        self._engines = engines
        self._awake = keep_awake or NoKeepAwake()  # holds off sleep for the length of each burn
        self._settings = settings
        self._library = library
        self._cache = cache
        self._ffmpeg = ffmpeg
        self._data_dir = data_dir
        self._media_base = media_base
        self._lock = threading.RLock()
        self._publish: Callable[[dict], None] = lambda snapshot: None

        self._disc = Disc(mode=settings.get("default_mode"))
        self._colors = itertools.count()
        self._audio_keys = cache.keys()
        self._art_keys = cache.art_keys()  # the songs with a picture (see cache.py)
        self._art_busy: set[str] = set()  # pictures being fetched
        self._covers = (data_dir or cache.folder) / "covers"  # discs' own covers, <disc id>.jpg (see set_cover)
        self._tidy_covers()
        self._burn: dict | None = None
        self._done: dict | None = None
        self._failure: dict | None = None
        self._burn_log: BurnLog | None = None  # the latest burn's (see burnlog.py)
        self._speeds = DriveSpeeds(data_dir / "drive-speeds.json" if data_dir else None)
        self._burning_on: tuple[str, str] = ("", "")  # the drive's name and the disc's maker, for the speeds
        self._copies = 1  # how many copies the next burn makes
        self._drive_choice = ""  # the burner picked on the Burn screen ("" = the first), or EVERY_BURNER
        self._run: dict | None = None  # the copies being burned (see _burn_copies)
        self._image: dict | None = None  # a disc image (.iso) being burned as it is, not the disc (see burn_image)
        self._disc_ready = threading.Event()  # the next copy's blank disc is in
        self._chosen = threading.Event()  # after a failed copy: try again, skip it or stop
        self._notice: dict | None = None
        self._notice_ids = itertools.count(1)
        self._tools = engines.tools.status()
        self._tools_busy = False
        self._setup_complete = bool(settings.get("setup_done")) and self._tools_ready()
        self._phase = IDLE if self._setup_complete else SETUP
        self._drives = engines.burner.drives()
        self._cd_text = engines.burner.cd_text()  # whether this burner can write song names, and if not why
        self._slots = threading.Semaphore(self.MAX_PARALLEL_DOWNLOADS)
        self._burn_cancel = threading.Event()
        self._closing = threading.Event()
        self._visible = True  # the window can be seen; while it can't, the drives aren't checked
        self._poll_now = threading.Event()
        self._burning_ids: list[str] = []
        self._burning_spans: list[tuple[str, str, float, float]] = []  # (id, key, start, end) seconds
        self._skip_failed = False
        self._reading = False
        self._rip_lock = threading.Lock()
        self._exporting: list[set[str]] = []  # the audio each folder being saved is made from
        self._saving_image = False  # a disc image is being saved: one at a time, as each takes a minute or two
        self._key_locks: dict[str, threading.Lock] = {}  # one download of each song at a time
        self._rip_tracks: dict[int, DiscTrack] = {}  # the CD being edited: track number -> what was read
        self._rip_drive = ""
        self._watching = False
        self._burn_thread: threading.Thread | None = None
        self._close_warned = -CLOSE_AGAIN_SECONDS  # when closing mid-burn was last refused (monotonic)

        if not self._setup_complete:
            self._background(self._run_setup)
        elif settings.get("auto_update") and not engines.demo:
            self._background(self._run_tools, "update", True)
        self._background(self._poll_drives)

    # ------------------------------------------------------------------ wiring

    def set_publisher(self, publish: Callable[[dict], None]) -> None:
        self._publish = publish
        self._changed()

    def shutdown(self, *_args) -> None:
        self._closing.set()
        self._burn_cancel.set()
        self._poll_now.set()

    def set_visible(self, visible: bool) -> None:
        """The window was hidden (minimised, covered up, on another desktop) or shown again."""
        self._visible = bool(visible)
        if self._visible:
            self._poll_now.set()  # catch up straight away

    def request_close(self, *_args) -> bool:
        """The window is about to close (pywebview's closing event). False keeps it open.

        While the laser is on, closing would ruin the disc, so the first try is refused with a
        warning. Trying again within a few seconds closes anyway, so a burn that has got stuck
        can never trap anyone in the app."""
        now = time.monotonic()
        with self._lock:
            step = (self._burn or {}).get("step") if self._phase == BURNING else None
            laser_on = step in LASER_STEPS and not self._burn_cancel.is_set()
            refuse_now = laser_on and now - self._close_warned > CLOSE_AGAIN_SECONDS
            if refuse_now:
                self._close_warned = now
        if refuse_now:
            what = "wiping the CD-RW" if step == "erase" else "burning a disc"
            self._notify(f"BurnIT is {what}. Closing now would stop it and ruin the disc, "
                         "so let it finish. To quit anyway, close BurnIT again.", "error")
            return False
        self.shutdown()
        return True

    def wait_for_burn(self, timeout: float = 15.0) -> None:
        """After the window has gone: give a burn stopped by closing time to stop its burner properly."""
        thread = self._burn_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)

    # ------------------------------------------------------------------ state

    def snapshot(self) -> dict:
        """Everything the window needs to draw itself, as plain JSON-friendly data."""
        with self._lock:
            summary = self._summary()
            slots = {s["id"]: s for s in summary.pop("slots")}
            tracks = []
            for t in self._disc.tracks:
                item = t.to_dict()
                slot = slots.get(t.id)
                item["fits"] = slot["fits"] if slot else True
                item["start"] = slot["start"] if slot else None
                item["end"] = slot["end"] if slot else None
                item["has_audio"] = t.key in self._audio_keys
                item["can_open"] = looks_like_youtube(t.url)
                item["art"] = t.key in self._art_keys
                tracks.append(item)
            library = self._library.summaries()
            for entry in library:
                for t in entry["tracks"]:
                    t["has_audio"] = t["key"] in self._audio_keys
                entry["art"] = self._art_of(t["key"] for t in entry["tracks"])
            done = self._done and {**self._done, "art": self._art_of(t.get("key") for t in self._done["tracks"])}
            burn = dict(self._burn) if self._burn else None
            if burn is not None:
                burn.update(self._current_track(burn.get("written", 0.0)))
            return {
                "app": APP_NAME,
                "version": __version__,
                "demo": self._engines.demo,
                "platform": sys.platform,
                "phase": self._phase,
                "disc": {"id": self._disc.id, "name": self._disc.name, "mode": self._disc.mode, "tracks": tracks,
                         "origin": self._disc.origin, "cover": self._disc.cover,
                         "art": self._art_of(t.key for t in self._disc.tracks if t.status != ERROR)},
                "capacity": summary,
                "burn": burn,
                "done": done,
                "failure": self._failure,
                "image": {k: self._image[k] for k in ("name", "bytes", "seconds")}
                if self._image and self._phase != IDLE else None,
                "drives": [dict(asdict(d), speed=self._speed_for(d)) for d in self._drives],
                "drive_choice": self._drive_choice_now(),
                "copies": self._copies,
                "run": {k: self._run.get(k, 1 if k == "round" else None)
                        for k in ("copies", "copy", "round", "burned", "waiting", "choosing")}
                if self._run else None,
                "library": library,
                "settings": self._settings.to_dict(),
                "cd_text": {"able": self._cd_text[0], "why": self._cd_text[1]},
                "tools": [dict(t) for t in self._tools],
                "setup_complete": self._setup_complete,
                "data_folder": str(self._data_dir) if self._data_dir else "",
                "media": self._media_base,
                "reading_disc": self._reading,
                "notice": self._notice,
            }

    def _art_of(self, keys) -> list[str]:
        """Call with the lock held. The songs whose pictures make a disc's cover: the first four
        that have one (the window shows the first alone when there are fewer)."""
        found: list[str] = []
        for key in keys:
            if key and key in self._art_keys and key not in found:
                found.append(key)
                if len(found) == 4:
                    break
        return found

    def _current_track(self, written: float) -> dict:
        for index, (tid, key, start, end) in enumerate(self._burning_spans):
            if written < end:
                return {"current": index, "current_id": tid, "current_key": key}
        return {"current": None, "current_id": None, "current_key": None}

    # ------------------------------------------------------------------ links and tracks

    def add_link(self, url: str) -> dict:
        url = (url or "").strip()
        if not url:
            return refuse("Paste a YouTube link first.")
        if not looks_like_youtube(url):
            return refuse("That doesn’t look like a YouTube link.")
        vid = video_id(url)
        with self._lock:
            if self._phase == BURNING:
                return refuse("Wait for this burn to finish first.")
            if any(t.url == url or (vid and t.key == safe_key(vid)) for t in self._disc.tracks):
                return refuse("That song is already on this disc.")
            track = Track(id=new_id(), url=url, title=url, color=self._next_color(),
                          key=safe_key(vid) if vid else "")
            self._disc.tracks.append(track)
        self._changed()
        self._background(self._resolve, track.id)
        return ok(id=track.id)

    def tell(self, text: str, tone: str = "info") -> None:
        """Show a message in the window (for main.py, which has nothing else to say it with)."""
        self._notify(text, tone)

    def add_files(self, paths: list[str], dropped: bool = False) -> dict:
        """Music files from this computer, dropped on the window or chosen in the file picker.

        Each is copied into the cache like a download (so the original can move afterwards),
        once its tags have been read for the song's name and length. dropped: nobody waits for
        the answer, so say what went wrong on screen."""
        def answer(result: dict) -> dict:
            if dropped and not result["ok"]:
                self._notify(result["message"], "error")
            return result

        with self._lock:
            if self._phase == BURNING:
                return answer(refuse("Wait for this burn to finish first."))
        picked = music_files(list(paths or [])[:MAX_FILES])
        unreadable = list(picked.unreadable)
        # Disc images: each CUE sheet's music tracks come in, and the files it plays from don't
        # come in again by themselves (a folder holding album.cue and its WAVs, say).
        sheets, problems = [], []
        for path in [p for p in picked.found if is_cue(str(p))]:
            try:
                sheets.append(image.read_cue(path))
            except ValueError as e:
                problems.append(str(e))
            except OSError:
                unreadable.append(path.name)
        inside = {os.path.normcase(os.path.realpath(f)) for sheet in sheets for f in sheet.files()}
        keyed = []
        for path in picked.found:
            if is_cue(str(path)) or os.path.normcase(os.path.realpath(path)) in inside:
                continue
            try:
                keyed.append((path, file_key(path)))
            except (OSError, ValueError):
                unreadable.append(path.name)
        from_images = []  # (sheet, its music tracks, their keys)
        for sheet in sheets:
            music = sheet.audio()
            if not music:
                problems.append(f"There’s no music in “{sheet.path.name}”, only data.")
                continue
            if len(music) < len(sheet.tracks):
                problems.append(f"“{sheet.path.name}” has a data track too, which was left out.")
            try:
                from_images.append((sheet, music, [image_key(sheet, t.number) for t in music]))
            except OSError:
                unreadable.append(sheet.path.name)
        added, already = [], 0
        with self._lock:
            if self._phase == BURNING:
                return answer(refuse("Wait for this burn to finish first."))
            have = {t.key for t in self._disc.tracks if t.key}
            fresh = not self._disc.tracks
            for path, key in keyed:
                if key in have:
                    already += 1
                    continue
                have.add(key)
                track = Track(id=new_id(), url="", title=title_from_file(path), color=self._next_color(),
                              key=key, source="file", path=str(path))
                self._disc.tracks.append(track)
                added.append(track.id)
            for sheet, music, keys in from_images:
                for t, key in zip(music, keys):
                    if key in have:
                        already += 1
                        continue
                    have.add(key)
                    track = Track(id=new_id(), url="", title=t.title or f"Track {t.number}",
                                  artist=t.performer or sheet.performer, color=self._next_color(), key=key,
                                  source="file", path=str(sheet.path), disc_track=t.number)
                    self._disc.tracks.append(track)
                    added.append(track.id)
            if fresh and len(from_images) == 1 and from_images[0][0].title and self._disc.name == Disc.name:
                self._disc.name = from_images[0][0].title[:80]  # a new disc takes the image's name
        if added:
            self._changed()
            self._background(self._read_files, added)

        def names(items: list[str]) -> str:
            return ", ".join(items[:3]) + (f" and {len(items) - 3} more" if len(items) > 3 else "")

        notes = list(problems)
        if picked.skipped:
            notes.append(f"Skipped {names(picked.skipped)}: only music files can go on a disc.")
        if unreadable:
            notes.append(f"Couldn’t open {names(unreadable)}. Check it’s still there and that you can open it.")
        if already:
            notes.append("That file is already on this disc." if already == 1 and not added
                         else f"{already} of them {'was' if already == 1 else 'were'} already on this disc.")
        if picked.too_big:
            notes.append("That was a lot to look through, so BurnIT stopped early. Drop the folders with the music in instead.")
        elif len(picked.found) >= MAX_FILES:
            notes.append(f"BurnIT took the first {MAX_FILES} songs. That’s more than a CD holds already.")
        if not added:
            if not picked.found and not picked.skipped and not unreadable:
                return answer(refuse(" ".join(notes) or "There’s no music in there. BurnIT takes MP3, M4A, FLAC, "
                                                        "WAV, AIFF, OGG and other music files."))
            return answer(refuse(" ".join(notes) or "None of those could be added."))
        if notes:
            self._notify(" ".join(notes))
        return ok(added=len(added), ids=added)

    def remove_track(self, track_id: str) -> dict:
        with self._lock:
            if self._phase == BURNING:
                return refuse("The tracks can’t change while the disc is burning.")
            track = self._find(track_id)
            if track is None:
                return refuse("That track is already gone.")
            self._disc.tracks.remove(track)
            # Its downloaded audio goes too, unless another track here or a disc in the library
            # still uses it (copies of a CD can't be downloaded again).
            key = track.key
            drop = (bool(key) and key in self._audio_keys and all(t.key != key for t in self._disc.tracks)
                    and not any(key in keys for keys in self._exporting))  # a folder being saved still needs it
        if drop and key not in self._library.keys():
            self._cache.remove(key)
            with self._lock:
                self._audio_keys.discard(key)
        self._changed()
        return ok()

    def move_track(self, track_id: str, to_index: int) -> dict:
        with self._lock:
            if self._phase == BURNING:
                return refuse("The tracks can’t change while the disc is burning.")
            track = self._find(track_id)
            if track is None:
                return refuse("That track is already gone.")
            tracks = self._disc.tracks
            tracks.remove(track)
            tracks.insert(max(0, min(len(tracks), int(to_index))), track)
        self._changed()
        return ok()

    def rename_track(self, track_id: str, title: str) -> dict:
        title = " ".join(str(title or "").split())[:120]
        if not title:
            return refuse("Give the track a name.")
        with self._lock:
            track = self._find(track_id)
            if track is None:
                return refuse("That track is already gone.")
            track.title = title
        self._changed()
        return ok(title=title)

    def open_source(self, track_id: str) -> dict:
        """Open the track's YouTube page in the normal web browser."""
        with self._lock:
            track = self._find(track_id)
            url = track.url if track else ""
        if not looks_like_youtube(url):
            return refuse("This track didn’t come from YouTube.")
        try:
            webbrowser.open(url)
        except Exception:
            return refuse("Couldn’t open the web browser.")
        return ok()

    def retry_track(self, track_id: str) -> dict:
        with self._lock:
            track = self._find(track_id)
            if track is None or track.status != ERROR:
                return refuse("There’s nothing to retry for that track.")
            track.error_kind = track.error = ""
            if track.source == "disc":
                track.status = QUEUED
                job = (self._rip_queue,)
            elif track.source == "file":
                track.status = RESOLVING  # read it again: the file may have been put back or replaced
                job = (self._read_files, [track_id])
            elif track.duration > 0 and track.key:
                track.status = QUEUED
                job = (self._download, track_id)
            else:
                track.status = RESOLVING
                job = (self._resolve, track_id)
        self._changed()
        self._background(*job)
        return ok()

    def find_another(self, track_id: str) -> dict:
        with self._lock:
            track = self._find(track_id)
            if track is None:
                return refuse("That track is already gone.")
            if track.source == "disc":
                return refuse("This one was copied off a CD, so there’s nothing to search for.")
            if track.source == "file":
                return refuse("This one is a file from your computer, so there’s nothing to search for.")
            if track.status != ERROR:
                return refuse("That track is fine now, or another copy is already being looked for.")
            if not track.title or track.title == track.url:
                return refuse("There’s no song name to search for, so remove this one instead.")
            title, artist, duration = track.title, track.artist, track.duration
            exclude = {track.key}
            track.status, track.error_kind, track.error = RESOLVING, "", ""
        self._changed()
        self._background(self._find_alternative, track_id, title, artist, duration, exclude)
        return ok()

    def show_problems(self) -> dict:
        with self._lock:
            if not any(t.status == ERROR for t in self._disc.tracks):
                return refuse("Every track is fine.")
            if self._phase != BURNING:
                self._phase = DOWNLOAD_PROBLEMS
        self._changed()
        return ok()

    # ------------------------------------------------------------------ the disc

    def set_mode(self, mode: str) -> dict:
        if mode not in ("audio", "mp3"):
            return refuse("Unknown disc type.")
        with self._lock:
            if self._phase == BURNING:
                return refuse("The disc type can’t change while burning.")
            self._disc.mode = mode
        self._changed()
        return ok()

    def rename_disc(self, name: str) -> dict:
        name = " ".join(str(name or "").split())[:60] or "Untitled mix"
        with self._lock:
            self._disc.name = name
        self._changed()
        return ok(name=name)

    def new_disc(self) -> dict:
        with self._lock:
            if self._phase == BURNING:
                return refuse("Wait for this burn to finish first.")
            if self._run is not None:  # copies waiting for their next disc: stop them first (see dismiss)
                return refuse("Wait for these copies to finish first.")
            self._disc = Disc(mode=self._settings.get("default_mode"))
            self._phase, self._done, self._failure = IDLE, None, None
        self._changed()
        return ok()

    def open_disc(self, disc_id: str) -> dict:
        """Put a library disc back on the table. Nothing downloads until you burn it."""
        entry = self._library.get(disc_id)
        if entry is None:
            return refuse("That disc isn’t in your library any more.")
        # Files are looked for first, without holding everything up: one on a sleeping drive can take a while.
        there = {str(item.get("path")) for item in entry.get("tracks", [])
                 if item.get("source") == "file" and is_file(str(item.get("path") or ""))}
        with self._lock:
            if self._phase == BURNING:
                return refuse("Wait for this burn to finish first.")
            if self._run is not None:
                return refuse("Wait for these copies to finish first.")
            disc = Disc(name=str(entry.get("name") or "Untitled mix"), mode=entry.get("mode", "audio"),
                        id=str(entry.get("id") or disc_id), cover=str(entry.get("cover") or ""))
            if disc.cover and not self._has_cover(disc.id):
                disc.cover = ""
            for item in entry.get("tracks", []):
                url = str(item.get("url") or "")
                key = str(item.get("key") or "") or (safe_key(video_id(url)) if url else "")
                source = item.get("source") or ("youtube" if url else "disc")
                if any((url and t.url == url) or (key and t.key == key) for t in disc.tracks):
                    continue
                track = Track(id=new_id(), url=url, title=str(item.get("title") or url or "Track"),
                              artist=str(item.get("artist") or ""), duration=float(item.get("duration") or 0),
                              color=int(item.get("color") or 0) % PALETTE_SIZE, key=key, source=source,
                              path=str(item.get("path") or ""),
                              disc_track=int(item.get("disc_track") or 0) if source == "file" else 0)
                if key in self._audio_keys:
                    track.status = READY
                    if source == "file":  # its copy's own length: a file's header can be wrong
                        track.duration = float(self._cache.meta(key).get("duration") or 0) or track.duration
                elif source == "file":
                    if track.path in there:
                        track.status = SAVED  # copied in again when you burn
                    else:
                        track.status, track.error_kind = ERROR, "missing"
                        track.error = missing_file(track.path)
                elif source == "disc":
                    track.status, track.error_kind = ERROR, "disc"
                    track.error = "This one was copied off a CD, and that copy was cleared. Use Edit a disc with the original CD."
                elif track.duration > 0:
                    track.status = SAVED
                else:
                    track.status = RESOLVING
                disc.tracks.append(track)
            self._disc = disc
            self._phase, self._done, self._failure = IDLE, None, None
            unread = [t.id for t in disc.tracks if t.status == RESOLVING]
            # Songs saved before BurnIT kept their pictures get them now
            pictures = [self._art_job(t) for t in disc.tracks if t.status in (READY, SAVED) and t.key not in self._art_keys]
        self._changed()
        for track_id in unread:  # only links whose length was never known need a quick look
            self._background(self._resolve, track_id, False)
        if pictures:
            self._background(lambda: [self._find_art(*job) for job in pictures])
        return ok()

    def save_disc(self) -> dict:
        """Keep the disc being made in the library without burning it, to open and burn later.
        Saving it again keeps the newer version, and burning it turns it into the disc burned."""
        with self._lock:
            if self._phase == BURNING:
                return refuse("Wait for this burn to finish first.")
            disc = self._disc
            kept = [t for t in disc.tracks if t.status != ERROR]
            if not kept:
                return refuse("Add some tracks first.")
            tracks = [library_track(t) for t in kept]
            left_out = len(disc.tracks) - len(kept)
            name, mode, disc_id, cover = disc.name, disc.mode, disc.id, disc.cover
            total = capacity.summarize(kept, mode, self._settings.get("disc_minutes"))["used"]
        entry_id = self._keep_as(disc_id)
        again = entry_id == disc_id and self._library.get(disc_id) is not None
        try:
            cover = self._carry_cover(disc_id, entry_id, cover)
            self._library.put(entry_id, name, mode, tracks, total, burned=False, cover=cover)
        except OSError as e:
            return refuse(f"Couldn’t save the disc to your library: {e.strerror or e}.")
        with self._lock:
            if self._disc is disc:
                disc.id = entry_id  # so saving it again, or burning it, keeps this one up to date
        problems = (f" Left out {left_out} track{'s' if left_out > 1 else ''} with "
                    f"{'problems' if left_out > 1 else 'a problem'}." if left_out else "")
        self._notify((f"Updated “{name}” in your library." if again
                      else f"Saved “{name}” to your library, to burn later.") + problems)
        return ok()

    def _keep_as(self, disc_id: str) -> str:
        """The library id to keep the disc being made under: its own, unless that's one burned
        before (then saving or burning it again makes a new one, and the burned one stays)."""
        kept = self._library.get(disc_id)
        return disc_id if kept is None or not kept.get("burned_at") else uuid.uuid4().hex[:10]

    def rename_library_disc(self, disc_id: str, name: str) -> dict:
        name = " ".join(str(name or "").split())[:60]
        if not name:
            return refuse("Give the disc a name.")
        if not self._library.rename(disc_id, name):
            return refuse("That disc isn’t in your library any more.")
        self._changed()
        return ok(name=name)

    def remove_library_disc(self, disc_id: str) -> dict:
        entry = self._library.get(disc_id)
        if entry is None or not self._library.remove(disc_id):
            return refuse("That disc isn’t in your library any more.")
        with self._lock:
            in_use = disc_id in (self._disc.id, (self._done or {}).get("id"))
        if not in_use:
            self._delete_cover(disc_id)
        self._notify(f"Removed “{entry.get('name') or 'Untitled mix'}” from your library.")
        return ok()

    def edit_disc(self) -> dict:
        """Read the CD in the burner and lay its tracks out to edit. Copying them happens after."""
        with self._lock:
            if self._phase == BURNING:
                return refuse("Wait for this burn to finish first.")
            if self._run is not None:
                return refuse("Wait for these copies to finish first.")
            if self._reading:
                return refuse("Already reading the disc.")
            self._reading = True
        self._changed()
        try:
            drives = self._engines.burner.drives()
            drive = drives[0] if drives else None
            if drive is None:
                return refuse("No CD drive found. Plug one in and try again.")
            if drive.media == "none":
                return refuse("Put the CD you want to edit in the drive first.")
            if drive.media == "blank":
                return refuse("That disc is blank, so there’s nothing on it to edit.")
            if drive.media == "wrong":
                return refuse("That isn’t an audio CD.")
            ok_reader, why = self._engines.reader.available()
            if not ok_reader:
                return refuse(why)
            try:
                found = self._engines.reader.read(drive.id)
            except EngineError as e:
                return refuse(e.message)
            except Exception:
                return refuse("Couldn’t read that disc. Clean it, put it back in and try again.")
            match = self._match_library(found)
            fp = disc_fingerprint(found)
            with self._lock:
                disc = Disc(name=(match or {}).get("name") or "Edited disc", mode="audio",
                            origin={"drive": drive.id, "drive_name": drive.name,
                                    "matched": (match or {}).get("name", ""), "tracks": len(found)})
                known = (match or {}).get("tracks", [])
                for i, dt in enumerate(found):
                    info = known[i] if i < len(known) else {}
                    key = f"cd-{fp}-{dt.number:02d}"
                    track = Track(id=new_id(), url=str(info.get("url") or ""),
                                  title=str(info.get("title") or dt.title or f"Track {dt.number}"),
                                  artist=str(info.get("artist") or dt.artist or ""), duration=dt.duration,
                                  color=self._next_color(), key=key, source="disc", disc_track=dt.number)
                    track.status = READY if key in self._audio_keys else QUEUED
                    disc.tracks.append(track)
                self._disc = disc
                self._phase, self._done, self._failure = IDLE, None, None
                self._rip_tracks = {t.number: t for t in found}
                self._rip_drive = drive.id
            self._changed()
            self._background(self._rip_queue)
            name = (match or {}).get("name")
            return ok(tracks=len(found), matched=name or "")
        finally:
            with self._lock:
                self._reading = False
            self._changed()

    def _match_library(self, found: list[DiscTrack]) -> dict | None:
        """A library disc with the same number of tracks and the same lengths (to a second or two)."""
        for summary in self._library.summaries():
            if not summary["burned_at"]:
                continue  # saved for later: it can't be in the drive
            entry = self._library.get(summary["id"]) or {}
            tracks = entry.get("tracks", [])
            if len(tracks) != len(found):
                continue
            if all(abs(float(t.get("duration") or 0) - d.duration) <= 2.5 for t, d in zip(tracks, found)):
                return entry
        return None

    # ------------------------------------------------------------------ burning

    def start_burn(self, skip_failed: bool = False) -> dict:
        with self._lock:
            if self._phase == BURNING:
                return refuse("Already burning.")
            if self._run is not None:
                return refuse("Wait for these copies to finish first.")
            summary = self._summary()
            if summary["count"] == 0 and summary["waiting"] == 0 and not summary["failed"]:
                return refuse("Add some tracks first.")
            if summary["count"] == 0 and summary["waiting"] == 0 and skip_failed:
                return refuse("Every track has a problem, so there’s nothing to burn yet.")
            if summary["over"]:
                return refuse("These tracks are too long for one disc.")
            self._image = None  # the disc's music now, not a disc image
            if summary["failed"] and not skip_failed:
                self._phase = DOWNLOAD_PROBLEMS
                result = "problems"
                saved = []
            else:
                self._skip_failed = bool(skip_failed)
                saved = self._queue_saved()
                result = self._check_disc_and_begin()
        self._changed()
        for track_id in saved:  # library tracks download now, while you find a blank disc
            self._background(self._download, track_id)
        return ok(step=result)

    def _queue_saved(self) -> list[str]:
        ids = []
        for t in self._disc.tracks:
            if t.status == SAVED:
                t.status, t.progress = QUEUED, 0.0
                ids.append(t.id)
        return ids

    def continue_burn(self) -> dict:
        """The user says a blank disc is in: close the tray (every burner's, burning on them all) and go."""
        with self._lock:
            if self._phase != NO_DISC:
                return refuse("Nothing is waiting for a disc.")
            trays = [d.id for d in self._burners()]
        closing = [self._background(self._engines.burner.close_tray, drive_id) for drive_id in trays]
        for thread in closing:  # each takes a few seconds to spin the disc up: all at once
            thread.join(30)
        with self._lock:
            if self._phase != NO_DISC:
                return ok(step="burning")
            result = self._check_disc_and_begin(force=True)
        if result == "no_disc":
            self._notify("There’s still no blank disc in the drive.", "error")
        else:
            self._changed()
        return ok(step=result)

    def erase_and_burn(self) -> dict:
        """Wipe the CD-RW in the drive, then burn onto it."""
        with self._lock:
            if self._phase != NO_DISC:
                return refuse("Nothing is waiting for a disc.")
            drive = next((d for d in self._burners() if d.media == "used" and d.rewritable), None)
            if drive is None:
                return refuse("Only a CD-RW can be wiped.")
            result = self._disc_in(drive, erase=True)
        self._changed()
        return ok(step=result)

    def retry_burn(self, speed: str = "8") -> dict:
        with self._lock:
            if self._phase != BURN_FAILED:
                return refuse("There’s no failed burn to retry.")
            name, maker = self._burning_on
            if speed in CHOICES["burn_speed"] and name:
                self._speeds.choose(name, maker, speed, self._settings.get("burn_speed"))
            run = self._run
            if run and run.get("choosing"):  # a copy failed: try it again on the next blank disc
                run["choice"] = "retry"
                self._ask_for_next_disc()
                self._chosen.set()
                result = "no_disc"
            else:
                self._failure = None
                result = self._check_disc_and_begin()
        self._changed()
        return ok(step=result)

    def skip_copy(self) -> dict:
        """A copy failed: leave it out and go on to the next one."""
        with self._lock:
            run = self._run
            if self._phase != BURN_FAILED or not run or not run.get("choosing"):
                return refuse("There’s no copy to skip.")
            run["choice"] = "skip"
            following = run["copy"] + max(1, run.get("round") or 1)  # the copy after the ones left out
            if following <= run["copies"]:
                run["copy"] = following  # so the window asks for that one
                self._ask_for_next_disc()
            self._chosen.set()
        self._changed()
        return ok()

    def stop_copies(self) -> dict:
        """Stop making copies: the ones burned so far are done."""
        with self._lock:
            run = self._run
            if not run or not (run.get("choosing") or run.get("waiting")):
                return refuse("No copies are waiting.")
            run["stop"] = True
            self._chosen.set()
            self._disc_ready.set()
        return ok()

    def set_copies(self, count: int) -> dict:
        """How many copies the next burn makes."""
        if not 1 <= count <= MAX_COPIES:
            return refuse(f"Make between 1 and {MAX_COPIES} copies.")
        with self._lock:
            if self._run is not None:
                return refuse("Wait for these copies to finish first.")
            self._copies = count
        self._changed()
        return ok()

    def burn_more(self, count: int) -> dict:
        """From the Done screen: burn this disc again, count more times."""
        if not 1 <= count <= MAX_COPIES:
            return refuse(f"Make between 1 and {MAX_COPIES} copies.")
        with self._lock:
            if self._phase != DONE or self._run is not None:
                return refuse("There’s no finished disc to copy.")
            self._phase, self._done, self._copies = IDLE, None, count
            if self._image is not None:  # the same disc image again
                result = self._check_disc_and_begin()
        if self._image is not None:
            self._changed()
            return ok(step=result)
        return self.start_burn(self._skip_failed)  # a song left out of the disc burned is left out again

    def burn_image(self, chosen: str) -> dict:
        """Burn a disc image (an .iso, picked in Python's own dialog) onto a CD as it is: a data
        disc, with nothing converted. It goes through the same steps as a disc's music (a blank
        disc, copies, every burner at once), and the disc being made on the Burn screen stays."""
        path = Path(chosen or "")
        if not chosen or not path.is_absolute() or path.suffix.lower() not in image.IMAGE_FILES:
            return refuse("Pick an .iso disc image.")
        if not is_file(str(path)):
            return refuse(f"BurnIT can’t find “{path.name}”.")
        problem = image.iso_problem(path)
        if problem:
            return refuse(problem)
        size = path.stat().st_size
        if image.image_seconds(size) > image.BIGGEST_CD:
            return refuse(f"“{path.name}” is {image.megabytes(size)}, more than any CD holds. "
                          "It needs a DVD and a program that burns them.")
        with self._lock:
            if self._phase == BURNING or self._run is not None:
                return refuse("Wait for this burn to finish first.")
            self._image = {"path": path, "name": path.name, "bytes": size, "seconds": image.image_seconds(size)}
            self._phase, self._done, self._failure = IDLE, None, None
            result = self._check_disc_and_begin()
            if result in ("no_drive", "too_small"):
                self._image = None
        self._changed()
        return ok(step=result)

    def choose_drive(self, choice: str) -> dict:
        """The burner the Burn screen picked: one drive's id, or EVERY_BURNER to burn copies on
        all of them at once."""
        with self._lock:
            if self._phase == BURNING or self._run is not None:
                return refuse("Wait for this burn to finish first.")
            ids = [d.id for d in self._drives]
            if choice == EVERY_BURNER:
                if len(ids) < 2:
                    return refuse("There’s only one burner.")
                self._copies = max(self._copies, min(len(ids), MAX_COPIES))  # a disc in each, to start with
            elif choice not in ids:
                return refuse("That burner isn’t connected any more.")
            self._drive_choice = choice
        self._changed()
        return ok()

    def set_drive_speed(self, speed: str) -> dict:
        """The person picked the speed for the burner (and the kind of disc in it)."""
        if speed not in CHOICES["burn_speed"]:
            return refuse("That isn’t a burn speed.")
        with self._lock:
            if self._phase == BURNING:
                return refuse("Wait for this burn to finish first.")
            chosen = self._burners()
            if not chosen:
                return refuse("No CD burner found.")
            drive = chosen[0]
            self._speeds.choose(drive.name, drive.maker, speed, self._settings.get("burn_speed"))
        self._changed()
        return ok()

    def cancel_burn(self) -> dict:
        with self._lock:
            if self._phase != BURNING:
                return refuse("Nothing is burning.")
        self._burn_cancel.set()
        return ok()

    def dismiss(self) -> dict:
        """Leave a result or problem screen and go back to editing the disc. Leaving while copies
        wait for the next disc (or for what to do about a failed one) stops them."""
        with self._lock:
            run = self._run
            if run and (run.get("waiting") or run.get("choosing")):
                run.update(stop=True, quiet=True)
                self._chosen.set()
                self._disc_ready.set()
            if self._phase in (DONE, NO_DISC, DOWNLOAD_PROBLEMS, BURN_FAILED):
                self._phase, self._done, self._failure = IDLE, None, None
                self._image = None
        self._changed()
        return ok()

    def export_folder(self, folder: str) -> dict:
        with self._lock:
            ready = [t for t in self._disc.tracks if t.status == READY and t.key in self._audio_keys]
            mode, name = self._disc.mode, self._disc.name
        if not ready:
            return refuse("No tracks are ready to save yet.")
        target = Path(folder) / file_name(name)
        self._background(self._run_export, ready, mode, name, target)
        return ok()

    @contextlib.contextmanager
    def _keeping_audio(self, tracks: list[Track]):
        """While these tracks are being saved somewhere: removing one meanwhile keeps its audio."""
        keys = {t.key for t in tracks}
        with self._lock:
            self._exporting.append(keys)
        try:
            yield
        finally:
            with self._lock:
                self._exporting.remove(keys)

    def _run_export(self, tracks: list[Track], mode: str, name: str, target: Path) -> None:
        with self._keeping_audio(tracks):
            self._save_folder(tracks, mode, name, target)

    def _save_folder(self, tracks: list[Track], mode: str, name: str, target: Path) -> None:
        try:
            target.mkdir(parents=True, exist_ok=True)
            lines = [name, ""]
            width = 3 if len(tracks) > 99 else 2
            for n, t in enumerate(tracks, 1):
                src = self._cache.path(t.key)
                gain = gain_for(self._cache.meta(t.key)) if self._settings.get("level_volume") else 0.0
                base = f"{n:0{width}d} {file_name(t.title)}"
                if mode == "mp3":
                    self._ffmpeg.to_mp3(src, target / f"{base}.mp3", t.title, t.artist, n, name, gain, t.duration)
                else:
                    self._ffmpeg.to_cd_audio(src, target / f"{base}.wav", "wav", gain, t.duration)
                lines.append(f"{n}. {t.title}" + (f" – {t.artist}" if t.artist else "") + f" ({fmt_length(t.duration)})")
            (target / "Tracklist.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        except (EngineError, OSError) as e:
            self._notify(f"Couldn’t save the folder: {getattr(e, 'message', e)}", "error")
            return
        self._notify(f"Saved {len(tracks)} track{'' if len(tracks) == 1 else 's'} to the folder “{target.name}”.")

    def image_name(self) -> dict:
        """Before the save dialog opens: whether this disc can be saved as a disc image, and the
        name to suggest for it."""
        with self._lock:
            tracks, mode, name = self._image_tracks()
        why = self._why_no_image(tracks, mode)
        return refuse(why) if why else ok(file_name=f"{file_name(name)}.cue")

    def export_image(self, chosen: str) -> dict:
        """Save the disc's ready tracks as a CUE/BIN image. chosen is where the system's save dialog
        put the .cue; the .bin goes beside it, with the same name."""
        with self._lock:
            tracks, mode, name = self._image_tracks()
        why = self._why_no_image(tracks, mode)
        if why:
            return refuse(why)
        path = Path(chosen)
        if not path.parent.is_dir():
            return refuse("That folder isn’t there any more.")
        # The .cue names the .bin in quotes, so the names stay plain (no quotes, colons or slashes).
        stem = file_name(path.stem if path.suffix.lower() in (".cue", ".bin") else path.name, 120)
        cue, bin_path = path.parent / f"{stem}.cue", path.parent / f"{stem}.bin"
        # The save dialog only asked about replacing the .cue: a .bin of that name that isn't
        # its own (another program's image, say) isn't replaced without asking.
        if bin_path.exists() and not cue.exists():
            return refuse(f"There’s already a file called “{bin_path.name}” there. Pick another name.")
        with self._lock:
            if self._saving_image:
                return refuse("A disc image is already being saved. Wait for it to finish first.")
            self._saving_image = True
        self._background(self._run_image, tracks, name, cue)
        self._notify("Saving the disc image. This takes a minute or two.")
        return ok()

    def _image_tracks(self) -> tuple[list[Track], str, str]:
        """Call with the lock held: what a disc image would hold, the disc's mode and its name."""
        ready = [t for t in self._disc.tracks if t.status == READY and t.key in self._audio_keys]
        return ready, self._disc.mode, self._disc.name

    @staticmethod
    def _why_no_image(tracks: list[Track], mode: str) -> str:
        if mode == "mp3":
            return "Disc images are for audio CDs. Switch to Audio CD to save one."
        if not tracks:
            return "No tracks are ready to save yet."
        if len(tracks) > image.MAX_TRACKS:
            extra = len(tracks) - image.MAX_TRACKS
            return f"A disc image holds at most {image.MAX_TRACKS} tracks. Remove {extra} to save one."
        return ""

    def _run_image(self, tracks: list[Track], name: str, cue: Path) -> None:
        try:
            with self._keeping_audio(tracks):
                self._save_image(tracks, name, cue)
        finally:
            with self._lock:
                self._saving_image = False

    def _save_image(self, tracks: list[Track], name: str, cue: Path) -> None:
        """One .bin of raw CD audio, the tracks 2 seconds apart, and the .cue that lists them."""
        bin_path = cue.with_suffix(".bin")
        part = bin_path.with_name(f"{bin_path.name}.{uuid.uuid4().hex[:8]}.part")
        layout: list[image.ImageTrack] = []
        try:
            # Each track is converted on its own first, outside BurnIT's work folder (which Clear cache empties).
            with tempfile.TemporaryDirectory(prefix="burnit-image-") as tmp, open(part, "wb") as out:
                sector = 0
                for t in tracks:
                    gap = None
                    if layout:  # the silence between this track and the last, marked INDEX 00
                        gap = sector
                        sector += image.write_gap(out)
                    raw = Path(tmp) / "track.raw"
                    gain = gain_for(self._cache.meta(t.key)) if self._settings.get("level_volume") else 0.0
                    self._ffmpeg.to_cd_audio(self._cache.path(t.key), raw, "raw", gain, t.duration)
                    layout.append(image.ImageTrack(t.title, t.artist, start=sector, gap=gap))
                    sector += image.append_audio(out, raw)
            part.replace(bin_path)
            sheet = image.cue_sheet(bin_path.name, name, cdtext.disc_performer([t.artist for t in tracks]), layout)
            cue.write_bytes(image.cue_bytes(sheet))
        except (EngineError, OSError) as e:
            part.unlink(missing_ok=True)
            self._notify(f"Couldn’t save the disc image: {getattr(e, 'message', e)}", "error")
            return
        count = f"{len(tracks)} track{'' if len(tracks) == 1 else 's'}"
        self._notify(f"Saved a disc image of {count}, as “{cue.name}” and “{bin_path.name}”.")

    # ------------------------------------------------------------------ the cover and a case insert

    def _cover_disc(self, which: str, what: str) -> tuple[dict | None, str]:
        """The disc a cover or a case insert is for, as {name, mode, tracks, total}: the Done
        screen's ("done"; a disc image has no cover), or the one being made on the Burn screen
        ("disc"). Else (None, why not), what being "save a cover" or "print an insert"."""
        with self._lock:
            if which != "disc":
                done = self._done
                if done and done.get("mode") != "iso":
                    return done, ""
                return None, f"There’s no finished disc to {what} for."
            if any(t.status == RESOLVING for t in self._disc.tracks):
                return None, "Wait until every song’s name and length have been read."
            kept = [t for t in self._disc.tracks if t.status != ERROR]
            if not kept:
                return None, f"Add some tracks first, to {what} for them."
            mode = self._disc.mode
            return {"name": self._disc.name, "mode": mode,
                    "tracks": [{"title": t.title, "artist": t.artist, "duration": t.duration} for t in kept],
                    "total": capacity.summarize(kept, mode, self._settings.get("disc_minutes"))["used"]}, ""

    def cover_name(self, which: str = "done") -> dict:
        """What the cover's file is called, before the save dialog opens."""
        disc, why = self._cover_disc(which, "save a cover")
        if disc is None:
            return refuse(why)
        return ok(file_name=f"{file_name(disc['name'])} cover.png")

    def save_cover(self, chosen: str, data: str, which: str = "done") -> dict:
        """The cover the page drew (a PNG), saved where the person picked in the save dialog."""
        disc, why = self._cover_disc(which, "save a cover")
        if disc is None:
            return refuse(why)
        png = insert.cover_png(data)
        if png is None:
            return refuse("The cover didn’t come through. Try once more.")
        target = Path(chosen or "")
        if not chosen or not target.is_absolute():
            return refuse("Pick where to save the cover.")
        if target.suffix.lower() != ".png":  # the save dialog asked about the name without it
            target = target.with_name(target.name + ".png")
            if target.exists():
                return refuse(f"There’s already a file called “{target.name}” there. Pick another name.")
        try:
            target.write_bytes(png)
        except OSError as e:
            return refuse(f"Couldn’t save the cover: {e.strerror or e}.")
        self._notify(f"Saved the cover as “{target.name}”.")
        return ok()

    def print_insert(self, data: str, which: str = "done") -> dict:
        """A case insert (see insert.py) for the disc on the Done screen, or the one being made,
        with the cover the page drew: it's kept in the data folder's inserts folder and opens in the
        web browser to print."""
        disc, why = self._cover_disc(which, "print an insert")
        if disc is None:
            return refuse(why)
        png = insert.cover_png(data)
        if png is None:
            return refuse("The cover didn’t come through. Try once more.")
        if self._data_dir is None:
            return refuse("There’s no data folder to keep the insert in.")
        target = self._data_dir / "inserts" / f"{file_name(disc['name'])}.html"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(insert.page(disc["name"], disc["mode"], disc["tracks"], disc["total"], png),
                              encoding="utf-8")
        except OSError as e:
            return refuse(f"Couldn’t make the insert: {e.strerror or e}.")
        try:
            opened = webbrowser.open(target.as_uri())
        except Exception:
            opened = False
        if not opened:
            return refuse(f"Couldn’t open your web browser. The insert is in BurnIT’s data folder: inserts/{target.name}")
        self._notify("The case insert is open in your web browser. Print it at actual size (100%), "
                     "then cut along the dotted lines.")
        return ok()

    # ------------------------------------------------------------------ a disc's own cover

    def _cover_of(self, which: str) -> tuple[str, str]:
        """Call with the lock held. The id of the disc to give a cover of the person's own: the Done
        screen's ("done"; a disc image has none) or the one being made ("disc"). Else ("", why not)."""
        if which == "disc":
            return self._disc.id, ""
        done = self._done
        if done and done.get("mode") != "iso" and done.get("id"):
            return str(done["id"]), ""
        return "", "There’s no finished disc to give a cover."

    def cover_check(self, which: str = "disc") -> dict:
        """Whether there's a disc to give a cover, before the file picker opens."""
        with self._lock:
            disc_id, why = self._cover_of(which)
        return ok() if disc_id else refuse(why)

    def set_cover(self, chosen: str, which: str = "disc") -> dict:
        """A picture the person picked in the system's own file picker, as the disc's cover in
        place of its songs' pictures. It's cut square from the middle."""
        with self._lock:
            disc_id, why = self._cover_of(which)
        if not disc_id:
            return refuse(why)
        if self._cover_file(disc_id) is None:
            return refuse("BurnIT doesn’t know which disc that cover is for.")
        if not is_file(chosen):
            return refuse(missing_file(chosen))
        made = self._covers / f"{uuid.uuid4().hex[:10]}.part.jpg"  # first, so a picture that won't read changes nothing
        try:
            try:
                self._ffmpeg.square_picture(Path(chosen), made, COVER_SIZE)
            except EngineError:
                return refuse(f"BurnIT couldn’t read “{Path(chosen).name}” as a picture. Try a JPEG or PNG.")
            if which == "disc":
                disc_id = self._own_id(disc_id)
                if not disc_id:
                    return refuse("The disc changed meanwhile. Try once more.")
            try:
                storage.replace(made, self._cover_file(disc_id))  # Windows: the window may be showing the old one
            except OSError as e:
                return refuse(f"Couldn’t keep that picture: {e.strerror or e}.")
        finally:
            try:
                made.unlink()
            except OSError:
                pass
        self._show_cover(disc_id, uuid.uuid4().hex[:8])
        self._notify("Your picture is the disc’s cover now.")
        return ok()

    def remove_cover(self, which: str = "disc") -> dict:
        """Back to the cover made from the songs' pictures."""
        with self._lock:
            disc_id, why = self._cover_of(which)
        if not disc_id:
            return refuse(why)
        if which == "disc":
            disc_id = self._own_id(disc_id)
            if not disc_id:
                return refuse("The disc changed meanwhile. Try once more.")
        self._show_cover(disc_id, "")
        self._delete_cover(disc_id)
        self._notify("The cover is made from the songs’ pictures again.")
        return ok()

    def _own_id(self, disc_id: str) -> str:
        """A disc opened from a burned one shares its id, and so its cover, until it's saved or
        burned as a disc of its own (see _keep_as). Its cover changing makes it one now, so the
        burned disc keeps its cover. Returns the disc's id, or "" if it's another disc meanwhile."""
        own = self._keep_as(disc_id)
        if own == disc_id:
            return own
        with self._lock:
            cover = self._disc.cover if self._disc.id == disc_id else ""
        cover = self._carry_cover(disc_id, own, cover)  # it keeps showing its cover till then
        with self._lock:
            if self._disc.id != disc_id:
                return ""
            self._disc.id, self._disc.cover = own, cover
        return own

    def _show_cover(self, disc_id: str, cover: str) -> None:
        """The disc with this id has this cover now (as Disc.cover): the one being made, the Done
        screen's (the same disc, once burned) and the library's."""
        with self._lock:
            if self._disc.id == disc_id:
                self._disc.cover = cover
            if self._done and self._done.get("id") == disc_id:
                self._done = {**self._done, "cover": cover}
        try:
            self._library.set_cover(disc_id, cover)
        except OSError:
            log.exception("couldn't keep the cover in the library")
        self._changed()

    def _cover_file(self, disc_id: str) -> Path | None:
        return self._covers / f"{disc_id}.jpg" if valid_key(disc_id) else None

    def _has_cover(self, disc_id: str) -> bool:
        path = self._cover_file(disc_id)
        return path is not None and path.is_file()

    def cover_path(self, disc_id: str) -> Path | None:
        """A disc's own cover, for the window (see server.py), if it has one."""
        return self._cover_file(disc_id) if self._has_cover(disc_id) else None

    def _carry_cover(self, from_id: str, to_id: str, cover: str) -> str:
        """A disc kept under another id (see _keep_as) takes a copy of its cover. Returns its
        cover, or "" if it has none (or its picture has gone)."""
        source, dest = self._cover_file(from_id), self._cover_file(to_id)
        if not cover or source is None or dest is None or not source.is_file():
            return ""
        if from_id != to_id:
            try:
                shutil.copyfile(source, dest)
            except OSError:
                return ""
        return cover

    def _delete_cover(self, disc_id: str) -> None:
        path = self._cover_file(disc_id)
        if path is not None:
            try:
                path.unlink()
            except OSError:
                pass

    def _tidy_covers(self) -> None:
        """Covers of discs that aren't in the library: the disc being made when BurnIT last closed,
        or a half-written one."""
        try:
            found = list(self._covers.iterdir())
        except OSError:
            return
        kept = self._library.ids()
        for path in found:
            if path.suffix == ".jpg" and path.stem not in kept:
                try:
                    path.unlink()
                except OSError:
                    pass

    # ------------------------------------------------------------------ setup, engine, settings

    def finish_setup(self) -> dict:
        with self._lock:
            if self._phase == SETUP:
                self._phase = IDLE
        self._changed()
        return ok()

    def update_engine(self) -> dict:
        with self._lock:
            if self._tools_busy:
                return refuse("The download engine is already updating.")
            self._tools_busy = True
        self._background(self._run_tools, "update", False, True)
        return ok()

    def save_setting(self, key: str, value) -> dict:
        try:
            self._settings.set(key, value)
        except (KeyError, ValueError) as e:
            return refuse(str(e))
        with self._lock:
            if key == "default_mode" and not self._disc.tracks:
                self._disc.mode = value
        if key.startswith("demo_"):
            self._refresh_drives()
        self._changed()
        return ok()

    def open_data_folder(self) -> dict:
        folder = self._data_dir
        if folder is None:
            return refuse("There’s no data folder to open.")
        try:
            if sys.platform == "win32":
                os.startfile(folder)  # noqa: S606 - opens Explorer on our own folder
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError:
            return refuse("Couldn’t open the library folder.")
        return ok()

    def clear_cache(self) -> dict:
        with self._lock:
            if self._phase == BURNING:
                return refuse("Wait for this burn to finish first.")
            # Downloads and copies off a CD work in the folder that's about to be cleared.
            if any(t.status in (DOWNLOADING, RIPPING) for t in self._disc.tracks):
                return refuse("Wait for the songs that are downloading or copying to finish first.")
            keep = {t.key for t in self._disc.tracks if t.key}.union(*self._exporting)
            # Still holding the lock, so no download or copy can start while the files go.
            freed = self._cache.clear(keep, self._library.keys())  # the library's discs keep their songs' pictures
            self._audio_keys = self._cache.keys()
            self._art_keys = self._cache.art_keys()
        self._notify(f"Cleared {freed / 1048576:.0f} MB of downloaded audio. This disc’s tracks were kept.")
        return ok()

    def refresh_drives(self) -> dict:
        self._refresh_drives()
        self._changed()
        return ok()

    def burn_log(self) -> dict:
        """The latest burn's log as text, for the Burn failed screen's Copy details."""
        with self._lock:
            burn_log = self._burn_log
        if burn_log is not None:
            return ok(text=burn_log.text())
        folder = self._data_dir / "logs" if self._data_dir else None
        logs = sorted(folder.glob("burn-*.log"), key=lambda p: p.stat().st_mtime) if folder and folder.is_dir() else []
        if logs:  # from before BurnIT was last started
            try:
                return ok(text=logs[-1].read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass
        return refuse("There’s no burn to show details of yet.")

    # ------------------------------------------------------------------ background jobs

    def _resolve(self, track_id: str, download: bool = True) -> None:
        with self._lock:
            track = self._find(track_id)
            if track is None:
                return
            url = track.url
        try:
            infos = self._engines.resolver.resolve(url)
            if not infos:
                raise EngineError("unavailable", "There’s nothing to download at this link.")
        except EngineError as e:
            self._fail(track_id, e)
            return
        except Exception:
            self._fail(track_id, EngineError("unavailable", "This link couldn’t be read."))
            return
        with self._lock:
            track = self._find(track_id)
            if track is None:
                return
            if not download and track.status != RESOLVING:
                return
            # A playlist: every video becomes a track, except songs already on the disc (the
            # first one included: two copies of one song would fetch it twice at once).
            others = [t for t in self._disc.tracks if t is not track]
            known = {t.key for t in others if t.key} | {t.url for t in others if t.url}
            fresh = []
            for info in infos:
                if info.key in known or info.url in known:
                    continue
                known.update({info.key, info.url})
                fresh.append(info)
            ids: list[str] = []
            if not fresh:
                self._disc.tracks.remove(track)
                text = ("That song is already on this disc." if len(infos) == 1
                        else "Every song in that playlist is already on this disc.")
                self._set_notice(text)
            else:
                self._apply(track, fresh[0])
                extra = []
                for info in fresh[1:]:
                    new = Track(id=new_id(), url=info.url, color=self._next_color())
                    self._apply(new, info)
                    extra.append(new)
                at = self._disc.tracks.index(track) + 1
                self._disc.tracks[at:at] = extra
                ids = [track.id] + [t.id for t in extra]
                if not download:
                    for t in [track, *extra]:
                        t.status = READY if t.key in self._audio_keys else SAVED
        self._changed()
        if download:
            for tid in ids:
                self._background(self._download, tid)

    def _find_alternative(self, track_id: str, title: str, artist: str, duration: float, exclude: set[str]) -> None:
        try:
            info = self._engines.resolver.find_alternative(title, artist, duration, exclude)
        except EngineError as e:
            self._fail(track_id, e)
            return
        except Exception:
            self._fail(track_id, EngineError("unavailable", "No other copy turned up."))
            return
        with self._lock:
            track = self._find(track_id)
            if track is None:
                return
            self._apply(track, info)
        self._changed()
        self._download(track_id)

    def _download(self, track_id: str) -> None:
        with self._slots:
            with self._lock:
                track = self._find(track_id)
                if track is None or track.status != QUEUED:
                    return
                if track.key and track.key in self._audio_keys:  # already downloaded once
                    track.status, track.progress = READY, 1.0
                    picture = self._art_job(track)
                    self._changed()
                    self._background(self._find_art, *picture)
                    return
                track.status, track.progress = DOWNLOADING, 0.0
                info = TrackInfo(track.url, track.title, track.artist, track.duration,
                                 track.key or safe_key(video_id(track.url)))
                track.key = info.key
                local = Path(track.path) if track.source == "file" else None  # copied in, not downloaded
                number = track.disc_track  # a disc image's track: which one
            self._changed()

            def progress(fraction: float) -> None:
                with self._lock:
                    current = self._find(track_id)
                    if current is None or current.status != DOWNLOADING:
                        raise Cancelled()  # removed while downloading
                    current.progress = max(0.0, min(1.0, float(fraction)))
                self._changed()

            dest = self._cache.new_path(info.key)
            with self._key_lock(info.key):  # the same song twice (a playlist repeating one being fetched)
                if info.key in self._audio_keys:  # the other one just fetched it
                    with self._lock:
                        track = self._find(track_id)
                        if track is not None and track.status == DOWNLOADING:
                            track.status, track.progress = READY, 1.0
                    self._changed()
                    return
                self._fetch(track_id, info, local, dest, progress, number)

    def _key_lock(self, key: str) -> threading.Lock:
        with self._lock:
            return self._key_locks.setdefault(key, threading.Lock())

    def _fetch(self, track_id: str, info: TrackInfo, local: Path | None, dest: Path, progress,
               number: int = 0) -> None:
        """Download a track's audio (or copy its file in), then mark it ready."""
        try:
            if local is not None:
                meta = self._copy_in(local, dest, info.duration, progress, number)
            else:
                meta = self._engines.downloader.download(info, dest, progress, self._closing)
        except Cancelled:
            return
        except EngineError as e:
            self._fail(track_id, e)
            return
        except Exception:
            self._fail(track_id, EngineError("file", f"Couldn’t copy “{local.name}”.") if local is not None
                       else EngineError("network", "The download stopped unexpectedly."))
            return
        self._cached(info.key, meta, info.duration)
        with self._lock:
            track = self._find(track_id)
            if track is None or track.status != DOWNLOADING:
                return
            track.status, track.progress = READY, 1.0
            real = float(self._cache.meta(info.key).get("duration") or 0)
            if track.duration <= 0 or (local is not None and real > 0):
                # A file's header can be well out (a VBR MP3 without its index): what fits on
                # the disc goes by the copy's real length.
                track.duration = real or track.duration
        self._changed()
        self._background(self._find_art, info.key, info, local, number)

    def _read_files(self, track_ids: list[str]) -> None:
        """Read each new file's tags (its song name, artist and length), then start copying it in."""
        for track_id in track_ids:
            try:
                if self._read_file(track_id):
                    self._background(self._download, track_id)
            except Exception:  # one odd file never leaves the rest stuck
                log.exception("reading a music file failed")
                self._fail(track_id, EngineError("file", "Couldn’t read this file."))

    def _read_file(self, track_id: str) -> bool:
        with self._lock:
            track = self._find(track_id)
            if track is None or track.status != RESOLVING:
                return False
            path, named = Path(track.path), track.title
        if not is_file(str(path)):
            self._fail(track_id, EngineError("missing", missing_file(str(path))))
            return False
        if is_cue(str(path)):
            return self._read_image_track(track_id, path)
        info = self._ffmpeg.probe(path)
        if not info["audio"]:
            self._fail(track_id, EngineError("file", f"There’s no music BurnIT can read in “{path.name}”. "
                                                     "It may be damaged, or not really a music file."))
            return False
        with self._lock:
            track = self._find(track_id)
            if track is None or track.status != RESOLVING:
                return False
            if track.title == named:  # not renamed meanwhile
                track.title = " ".join(info["title"].split())[:120] or track.title
            track.artist = " ".join(info["artist"].split())[:120]
            track.duration = info["duration"] or track.duration
            track.status, track.progress = QUEUED, 0.0
        self._changed()
        return True

    def _image_track(self, cue: Path, number: int) -> image.CueTrack:
        try:
            sheet = image.read_cue(cue)
        except OSError as e:
            raise EngineError("missing", missing_file(str(cue))) from e
        except ValueError as e:
            raise EngineError("file", str(e)) from e
        track = next((t for t in sheet.audio() if t.number == number), None)
        if track is None:
            raise EngineError("file", f"“{cue.name}” doesn’t have a track {number} any more.")
        return track

    def _read_image_track(self, track_id: str, cue: Path) -> bool:
        """A disc image's track: its length, from where it starts and ends in the image."""
        with self._lock:
            number = (self._find(track_id) or Track(id="", url="")).disc_track
        try:
            found = self._image_track(cue, number)
        except EngineError as e:
            self._fail(track_id, e)
            return False
        whole = None if found.end is not None or found.file_type in image.RAW_TYPES else self._ffmpeg.duration(found.file)
        seconds = image.track_seconds(found, whole)
        if seconds <= 0:
            self._fail(track_id, EngineError("file", f"Track {number} of “{cue.name}” has no music in it."))
            return False
        with self._lock:
            track = self._find(track_id)
            if track is None or track.status != RESOLVING:
                return False
            track.duration = seconds
            track.status, track.progress = QUEUED, 0.0
        self._changed()
        return True

    def _copy_in(self, src: Path, dest: Path, duration: float, progress, number: int = 0) -> dict | None:
        """A music file from this computer into the cache, kept like a download (see Ffmpeg.store).
        A disc image's track (number, in the CUE sheet src) is cut out of its image first."""
        if not is_file(str(src)):
            raise EngineError("missing", missing_file(str(src)))
        if is_cue(str(src)):
            found = self._image_track(src, number)
            with tempfile.TemporaryDirectory(prefix="burnit-cue-") as tmp:
                wav = Path(tmp) / "track.wav"
                try:
                    image.extract(found, wav, self._ffmpeg)
                except OSError as e:
                    raise EngineError("file", f"Couldn’t read track {number} of “{src.name}”: {e}") from e
                return self._copy_in(wav, dest, duration, progress)
        try:
            return self._ffmpeg.store(src, dest, duration or self._ffmpeg.duration(src), progress, self._closing)
        except EngineError as e:
            if not self._ffmpeg.available:
                raise
            raise EngineError("file", f"Couldn’t read the music in “{src.name}”. It may be damaged.") from e

    @staticmethod
    def _art_job(track: Track) -> tuple:
        """Call with the lock held. What _find_art needs for this track."""
        info = TrackInfo(track.url, track.title, track.artist, track.duration, track.key)
        return track.key, info, Path(track.path) if track.source == "file" else None, track.disc_track

    def _find_art(self, key: str, info: TrackInfo | None, local: Path | None, number: int = 0) -> None:
        """A song's picture, if it hasn't one yet: a YouTube video's thumbnail, or a music file's
        own artwork (else a picture of the album's cover in its folder). A copy off a CD has none.
        Never holds anything up: without one, the disc's cover is drawn from colours instead."""
        if not valid_key(key) or not self._ffmpeg.available:
            return
        with self._lock:
            if key in self._art_keys or key in self._art_busy:
                return
            self._art_busy.add(key)
        got = False
        try:
            dest = self._cache.art(key)
            if local is not None:
                got = self._file_art(local, number, dest)
            elif info is not None and looks_like_youtube(info.url):
                got = self._engines.downloader.artwork(info, dest)
        except Exception:
            log.exception("finding a song's picture failed")
        with self._lock:
            self._art_busy.discard(key)
            if got:
                self._art_keys.add(key)
        if got:
            self._changed()

    def _file_art(self, src: Path, number: int, dest: Path) -> bool:
        """A music file's own artwork, or else a picture of the album's cover beside it (also for
        a disc image's tracks): cover.jpg, folder.jpg, front.png and the like."""
        if not is_cue(str(src)):
            picture = self._ffmpeg.probe(src).get("picture", -1)
            if picture >= 0:
                try:
                    self._ffmpeg.square_picture(src, dest, ART_SIZE, stream=picture)
                    return True
                except EngineError:
                    pass
        try:
            beside = [p for p in src.parent.iterdir()
                      if p.suffix.lower() in PICTURES and p.stem.lower() in FOLDER_ART and p.is_file()]
        except OSError:
            return False
        for p in sorted(beside, key=lambda p: (FOLDER_ART.index(p.stem.lower()), p.name)):
            try:
                self._ffmpeg.square_picture(p, dest, ART_SIZE)
                return True
            except EngineError:
                continue
        return False

    def _cached(self, key: str, meta: dict | None, duration: float) -> None:
        """Note a newly cached track: its loudness and length go next to the audio."""
        self._cache.settle(key)
        record = dict(meta or {})
        record["duration"] = self._ffmpeg.duration(self._cache.path(key)) or duration  # the file's real length
        self._cache.save_meta(key, record)
        with self._lock:
            self._audio_keys.add(key)

    def _rip_queue(self) -> None:
        """Copy queued tracks off the CD, one at a time (there's one drive)."""
        if not self._rip_lock.acquire(blocking=False):
            return  # already copying; it'll pick up anything newly queued
        try:
            while not self._closing.is_set():
                with self._lock:
                    track = next((t for t in self._disc.tracks if t.source == "disc" and t.status == QUEUED), None)
                    if track is None:
                        return
                    disc_track = self._rip_tracks.get(track.disc_track)
                    drive_id = self._rip_drive
                    track.status, track.progress = RIPPING, 0.0
                    track_id, key = track.id, track.key
                self._changed()
                if disc_track is None:
                    self._fail(track_id, EngineError("disc", "Read the disc again with Edit a disc to copy this one."))
                    continue
                self._rip_one(track_id, key, drive_id, disc_track)
        finally:
            self._rip_lock.release()

    def _rip_one(self, track_id: str, key: str, drive_id: str, disc_track: DiscTrack) -> None:
        def progress(fraction: float) -> None:
            with self._lock:
                current = self._find(track_id)
                if current is None or current.status != RIPPING:
                    raise Cancelled()
                current.progress = max(0.0, min(1.0, float(fraction)))
            self._changed()

        work = self._cache.scratch_dir(f"rip-{key}")
        try:
            source = self._engines.reader.extract(drive_id, disc_track, work, lambda f: progress(0.75 * f), self._closing)
            meta = self._ffmpeg.to_flac(source, self._cache.new_path(key), disc_track.duration,
                                        lambda f: progress(0.75 + 0.25 * f), self._closing)
        except Cancelled:
            return
        except EngineError as e:
            self._fail(track_id, EngineError("disc", e.message))
            return
        except Exception:
            self._fail(track_id, EngineError("disc", "Couldn’t copy this track off the disc. Clean it and retry."))
            return
        finally:
            shutil.rmtree(work, ignore_errors=True)
        self._cached(key, meta, disc_track.duration)
        with self._lock:
            track = self._find(track_id)
            if track is not None and track.status == RIPPING:
                track.status, track.progress = READY, 1.0
        self._changed()

    def _poll_drives(self, every: float = 6.0) -> None:
        """Notice a disc going in or coming out, so the screens (and Edit a disc) stay current.

        Skipped while burning or copying off a CD, so the drive is never asked two things at once,
        and while the window is hidden, when nobody would see the answer. Asking wakes some drives."""
        while not self._closing.is_set():
            self._poll_now.wait(every)
            self._poll_now.clear()
            if self._closing.is_set() or not self._visible:
                continue
            with self._lock:
                busy = self._phase in (BURNING, NO_DISC) or self._reading or any(
                    t.status == RIPPING for t in self._disc.tracks)
            if busy:
                continue
            try:
                drives = self._engines.burner.drives()
            except Exception:
                continue
            with self._lock:
                if self._phase in (BURNING, NO_DISC):
                    continue
                changed = [asdict(d) for d in drives] != [asdict(d) for d in self._drives]
                self._drives = drives
            if changed:
                self._changed()

    def _refresh_drives(self) -> None:
        drives = self._engines.burner.drives()
        with self._lock:
            self._drives = drives

    def _check_disc_and_begin(self, force: bool = False) -> str:
        """Call with the lock held. Starts the burn if a blank disc is in (burning on every burner,
        one in each burner it needs, unless force: the person said go), else asks for one."""
        self._drives = self._engines.burner.drives()
        chosen = self._burners()
        if not chosen:
            ok_burner, why = self._engines.burner.available()
            self._set_notice(why if not ok_burner else "No CD burner found. Plug one in and try again.", "error")
            if not (self._run and self._run.get("waiting")):  # copies waiting for a disc keep asking for it
                self._phase = IDLE
            return "no_drive"
        drive = self._ready_to_start(chosen, force)
        if drive is None:
            self._phase = NO_DISC
            self._watch_for_disc()
            return "no_disc"
        return self._disc_in(drive)

    def _ready_to_start(self, chosen: list, force: bool):
        """Call with the lock held. The burner to start on: one with a blank disc (see _blank_in).
        Burning on every burner, each burner the copies left need must have one first, so they burn
        side by side, unless force (the person pressed "Disc's in"). None if it isn't time yet."""
        blank = self._blank_in(chosen)
        if blank is None or force or self._drive_choice != EVERY_BURNER:
            return blank
        left = self._run["copies"] - self._run["copy"] + 1 if self._run else self._copies
        ready = [d for d in chosen if d.media == "blank" and not self._too_small(d)]
        return blank if len(ready) >= min(left, len(chosen)) else None

    def _burners(self) -> list:
        """Call with the lock held. The burners a burn uses: the one picked on the Burn screen (the
        first, until one is), or every one of them with "Every burner at once"."""
        if not self._drives:
            return []
        if self._drive_choice == EVERY_BURNER:
            return list(self._drives)
        return [next((d for d in self._drives if d.id == self._drive_choice), self._drives[0])]

    def _drive_choice_now(self) -> str:
        """Call with the lock held. What the Burn screen's burner list shows as picked."""
        if self._drive_choice == EVERY_BURNER and len(self._drives) > 1:
            return EVERY_BURNER
        chosen = self._burners()
        return chosen[0].id if chosen else ""

    def _blank_in(self, drives: list):
        """Call with the lock held. A burner holding a blank disc the music fits on; failing that,
        one holding a blank disc (which _disc_in then says is too small); else None."""
        blank = [d for d in drives if d.media == "blank"]
        return next((d for d in blank if not self._too_small(d)), blank[0] if blank else None)

    def _speed_for(self, drive) -> dict:
        """The speed this drive burns at, and why (see speeds.py)."""
        return self._speeds.advice(drive.name, drive.maker, self._settings.get("burn_speed"))

    def _new_burn(self, drive, step: str) -> dict:
        return {
            "step": step,
            "drive": drive.id,
            "speed": self._speed_for(drive)["speed"],
            "written": 0.0,
            "total": 0.0,
            "percent": 0,
            "converted": 0,
            "eta": None,
            "started": None,
            "check": self._reads_back("iso" if self._image is not None else self._disc.mode),
            "burners": [],  # each burner's own progress, once burning (see _merge_burners)
        }

    def _begin(self, drive, erase: bool) -> str:
        """Call with the lock held. Start a run: one or more copies of the disc."""
        self._phase = BURNING
        self._burn_cancel.clear()
        self._burning_on = (drive.name, drive.maker)
        self._burn = self._new_burn(drive, "erase" if erase else "download")
        self._burning_spans = []
        self._run = {"copies": self._copies, "copy": 1, "burned": 0, "waiting": False, "choosing": False,
                     "stop": False, "started": None, "image": self._image}
        self._burn_thread = self._background(self._run_burn, drive.id, self._skip_failed, erase, self._burn_thread)
        return "burning"

    def _watch_for_disc(self) -> None:
        """While asking for a disc, look for one every few seconds and start by itself if allowed."""
        if self._watching:
            return
        self._watching = True

        def watch() -> None:
            turned_down = False  # the blank disc in is too small: wait for a different one
            try:
                while not self._closing.wait(3):
                    with self._lock:
                        if self._phase != NO_DISC:
                            return
                    drives = self._engines.burner.drives()
                    with self._lock:
                        if self._phase != NO_DISC:
                            return
                        changed = [asdict(d) for d in drives] != [asdict(d) for d in self._drives]
                        self._drives = drives
                        blank = self._ready_to_start(self._burners(), force=False)
                        go = (blank is not None and self._settings.get("auto_start")
                              and (changed or not turned_down))
                        started = go and self._disc_in(blank) == "burning"
                        turned_down = go and not started
                    if go or changed:
                        self._changed()
                    if started:
                        return
            finally:
                self._watching = False

        self._background(watch)

    def _start_log(self, drive_id: str) -> BurnLog:
        burn_log = BurnLog(self._data_dir / "logs" if self._data_dir else None)
        with self._lock:
            self._burn_log = burn_log
            drive = next((d for d in self._drives if d.id == drive_id), None)
            others = [d for d in self._burners() if d.id != drive_id] if self._drive_choice == EVERY_BURNER else []
            mode, name = self._disc.mode, self._disc.name
            job = (self._run or {}).get("image")
        s = self._settings
        burn_log.write(f"BurnIT {__version__}{' (demo)' if self._engines.demo else ''} on {platform.platform()}")
        if job is not None:
            mode = "iso"
            burn_log.write(f"Disc image: {job['path']} ({image.megabytes(job['bytes'])}), burned as it is")
        else:
            burn_log.write(f"Disc: “{name}”, {'an audio CD' if mode == 'audio' else 'an MP3 CD'}")
        if others:
            burn_log.write("Burning on every burner at once, a copy in each")
        for each in ([drive] if drive is not None else []) + others:
            burn_log.write(f"Drive: {describe_drive(each)}")
            advice = self._speed_for(each)
            why = {"settings": "the speed in Settings, as this drive has no record yet",
                   "worked": "it worked last time", "chosen": "chosen for this drive",
                   "failed": f"the last burn at {advice['failed']} failed"}[advice["why"]]
            burn_log.write(f"Speed for this drive{' and these discs' if advice['maker'] else ''}: "
                           f"{advice['speed']} ({why})")
        if drive is None:
            burn_log.write(f"Drive: {describe_drive(None)}")
        burn_log.write(f"Settings: speed {s.get('burn_speed')}, check after burning {'on' if s.get('verify') else 'off'}, "
                       f"eject {'on' if s.get('eject') else 'off'}, even out volume {'on' if s.get('level_volume') else 'off'}, "
                       f"song names (CD-Text) {self._cd_text_note(mode)}")
        return burn_log

    def _cd_text_note(self, mode: str) -> str:
        if mode != "audio":
            return "not on an MP3 CD" if mode == "mp3" else "not on a disc image"
        if not self._settings.get("cd_text"):
            return "off"
        return "on" if self._cd_text[0] else f"on, but not here: {self._cd_text[1]}"

    def _writes_cd_text(self, mode: str) -> bool:
        return mode == "audio" and bool(self._settings.get("cd_text")) and self._cd_text[0]

    def _run_burn(self, drive_id: str, skip_failed: bool, erase: bool, previous: threading.Thread | None) -> None:
        if previous is not None:
            previous.join(60)  # it's tidying away its converted audio, in the same scratch folder
        cancel = self._burn_cancel
        with self._lock:
            run = self._run
        work: Path | None = None
        burn_log = self._start_log(drive_id)
        self._awake.start()  # the computer going to sleep mid-burn would ruin the disc
        try:
            # 0. Wipe a CD-RW first, if asked.
            if erase:
                wiped = self._wipe(drive_id, burn_log, cancel)
                if wiped[0] == "cancelled":
                    self._finish_cancel(ruined=False)
                    return
                if wiped[0] == "failed":
                    self._finish_failure(wiped[1])
                    return
                if wiped[0] == "reinsert":  # wiped, but it came out: the window asks for it back
                    self._changed()
                    if not self._wait_for_disc():
                        self._finish_run([], 0, run["copies"], None)
                        return
                self._set_burn(step="download", percent=0, erased=True)

            job = (run or {}).get("image")
            if job is not None:  # a disc image: nothing to download or convert, it's burned as it is
                if not is_file(str(job["path"])):
                    self._finish_failure(EngineError("missing", missing_file(str(job["path"]))), before_burn=True)
                    return
                with self._lock:
                    self._burning_spans, self._burning_ids = [("image", "", 0.0, job["seconds"])], []
                self._set_burn(total=job["seconds"])
                items = [BurnItem(track_id="image", duration=job["seconds"], path=job["path"], title=job["name"])]
                self._burn_copies(drive_id, items, "iso", job["name"], burn_log, cancel)
                return

            # 1. Wait for any downloads (or copying off a CD) that are still going. A library
            #    track whose length was only just read turns up as saved, so it's queued here too.
            burn_log.step("Waiting for downloads to finish")
            while True:
                with self._lock:
                    late = self._queue_saved()
                    wanted = [t for t in self._disc.tracks if not (skip_failed and t.status == ERROR)]
                    failed = any(t.status == ERROR for t in wanted)
                    pending = any(t.status in BUSY for t in wanted)
                    if failed:
                        self._phase, self._burn = DOWNLOAD_PROBLEMS, None
                for track_id in late:
                    self._background(self._download, track_id)
                if failed:
                    burn_log.write("Stopped before burning: a track couldn’t be downloaded or copied.")
                    self._changed()
                    return
                if not pending:
                    break
                if cancel.wait(0.25):
                    self._finish_cancel(ruined=False)
                    return

            # 2. Check it all fits, now that every link has been read (Burn can be pressed while
            #    links are still being read, and those take no space until their length is known).
            with self._lock:
                ready = [t for t in self._disc.tracks if t.status == READY]
                mode, label = self._disc.mode, self._disc.name
                problem = self._why_not_burnable(ready, mode)
                if problem is not None:
                    self._burn, self._burning_spans = None, []
                    self._phase = problem[0]
                    if problem[1]:
                        self._set_notice(problem[1], "error")
            if problem is not None:
                burn_log.write(f"Stopped before burning: {problem[1] or problem[0]}")
                self._changed()
                return
            burn_log.write(f"{len(ready)} tracks:")
            for n, t in enumerate(ready, 1):
                source = {"file": "a file on this computer", "disc": "copied off a CD"}.get(t.source, "YouTube")
                burn_log.write(f"  {n:2d}. {t.title}{' – ' + t.artist if t.artist else ''}  {fmt_length(t.duration)} "
                               f"({t.duration:.2f} s, from {source})")

            # 3. Convert to CD audio (or MP3s), levelling the volume if asked.
            burn_log.step("Converting the audio")
            with self._lock:
                gap = capacity.GAP_SECONDS if mode == "audio" else 0.0
                spans, at = [], 0.0
                for t in ready:
                    length = capacity.track_length(t.duration, mode)
                    spans.append((t.id, t.key, at, at + length + gap))
                    at += length + gap
                self._burning_spans = spans
                self._burning_ids = [t.id for t in ready]
            self._set_burn(step="convert", converted=0, total=at)
            work = self._cache.scratch_dir("burn")
            try:
                items = self._convert(ready, mode, label, work, cancel)
            except Cancelled:
                self._finish_cancel(ruined=False)
                return
            except EngineError as e:
                self._finish_failure(e, before_burn=True)
                return

            # 4–6. Burn, check and eject each copy asked for, then save the disc to the library.
            self._burn_copies(drive_id, items, mode, label, burn_log, cancel)
        except Exception as e:  # something unforeseen: never leave the window stuck on "burning"
            log.exception("the burn stopped unexpectedly")
            burn_log.write(traceback.format_exc().rstrip())
            with self._lock:
                stuck = self._phase == BURNING
                step = (self._burn or {}).get("step")
            if stuck:
                try:
                    self._finish_failure(EngineError("burn", f"The burn stopped unexpectedly ({type(e).__name__}: {e})."),
                                         before_burn=step not in LASER_STEPS + ("verify",))
                except Exception:  # not even that: go back to the disc, saying so
                    log.exception("couldn't show what went wrong")
                    with self._lock:
                        self._phase, self._burn, self._burning_spans = IDLE, None, []
                        self._set_notice("The burn stopped unexpectedly. The burn log says more.", "error")
        finally:
            self._awake.stop()
            if work is not None:
                shutil.rmtree(work, ignore_errors=True)
            with self._lock:
                if self._run is run:  # still this one's: no outcome ended it (and no new run began)
                    # Stopped before any copy was burned (a download failed, or it didn't fit): the
                    # copies asked for stay, for "Burn without it" or "Try again".
                    self._run = None
                    if self._phase == NO_DISC and run.get("waiting"):  # stopped while asking for a disc
                        self._phase = IDLE
            self._changed()

    def _burn_copies(self, drive_id: str, items: list[BurnItem], mode: str, label: str, burn_log: BurnLog,
                     cancel: threading.Event) -> None:
        """Burn the converted tracks onto as many discs as were asked for.

        One burner burns them one after another. With "Every burner at once" they go in rounds,
        a disc in each burner that has a blank one, side by side. Between rounds the discs come
        out and the window asks for the next blank ones (with "Start as soon as a disc goes in"
        on, it carries straight on). A copy that fails asks whether to try it again, skip it or
        stop. Cancelling drops the copies not yet started."""
        with self._lock:
            run = self._run
            copies = run["copies"]
            run.update(total=self._burn["total"], spans=list(self._burning_spans))
            every = self._drive_choice == EVERY_BURNER
        results: list[tuple[str, bool, str]] = []  # (speed, checked, why not checked) for each good copy
        skipped, ruined = 0, None
        while len(results) + skipped < copies:
            left = copies - len(results) - skipped
            with self._lock:
                run["copy"] = len(results) + skipped + 1
                wipe = run.pop("wipe", "")
            if wipe:  # a CD-RW to wipe first: the id of the burner it's in
                if copies > 1:
                    burn_log.step(f"Copy {run['copy']} of {copies}")
                outcome = self._wipe(wipe, burn_log, cancel)
                if outcome[0] == "reinsert":  # wiped, but it came out: the window asks for it back
                    self._changed()
                    if not self._wait_for_disc():
                        break
                    continue
                if outcome[0] != "wiped":  # ("cancelled", False) or ("failed", error, False)
                    outcomes, drives = [outcome + ((None,) if outcome[0] == "failed" else ())], [self._drive(wipe)]
                else:
                    drive_id, wipe = wipe, ""  # burn onto it, first
            if not wipe:
                drives = self._round_drives(drive_id, left) if every else [self._drive(drive_id)]
                if not drives:  # the discs came out again: ask for them
                    with self._lock:
                        self._ask_for_next_disc()
                    self._changed()
                    if not self._wait_for_disc():
                        break
                    continue
                with self._lock:
                    run["round"] = len(drives)
                if copies > 1:
                    first = len(results) + skipped + 1
                    which = f"Copy {first}" if len(drives) == 1 else f"Copies {first}–{first + len(drives) - 1}"
                    burn_log.step(f"{which} of {copies}" + (f", on {', '.join(d.id for d in drives)}" if every else ""))
                outcomes = self._burn_round(drives, items, mode, label, burn_log, cancel,
                                            last=left <= len(drives))
            for drive, outcome in zip(drives, outcomes):
                if outcome[0] == "done":
                    self._speeds.worked(drive.name, drive.maker, outcome[1])  # it starts at this speed next time
                    results.append(outcome[1:])
            with self._lock:
                run.update(burned=len(results), copy=min(len(results) + skipped + 1, copies))
            cancelled = [o for o in outcomes if o[0] == "cancelled"]
            if cancelled:
                ruined = any(o[1] for o in cancelled)
                break
            failed = [(d, o) for d, o in zip(drives, outcomes) if o[0] == "failed"]
            if failed:
                drive, (_, error, after_burn, slot) = failed[0]
                with self._lock:  # the first is shown (and slowed down) by _finish_failure; the rest, here
                    for other, (_, _e, _a, other_slot) in failed[1:]:
                        self._slow_down((other.name, other.maker), other_slot or {}, other.id)
                if copies == 1:
                    self._finish_failure(error, after_burn=after_burn, slot=slot)
                    return
                # The window asks: try this copy again, skip it, or stop (see retry_burn, skip_copy, stop_copies).
                with self._lock:
                    run.update(choosing=True, choice="", copy=len(results) + skipped + 1, round=len(failed))
                    self._chosen.clear()
                self._finish_failure(error, after_burn=after_burn, slot=slot)
                while not self._chosen.wait(0.5):
                    if self._closing.is_set():
                        break
                with self._lock:
                    run["choosing"] = False
                    choice = "" if run.get("stop") else run.get("choice", "")
                what = f"copy {run['copy']}" if len(failed) == 1 else f"{len(failed)} copies"
                burn_log.write(f"Chosen after {what} failed: {choice or 'stop'}")
                if choice == "skip":
                    skipped += len(failed)
                    with self._lock:
                        run["copy"] = min(len(results) + skipped + 1, copies)
                if choice not in ("retry", "skip") or len(results) + skipped >= copies or not self._wait_for_disc():
                    break
                continue
            if len(results) + skipped < copies:
                with self._lock:
                    self._ask_for_next_disc()
                self._refresh_drives()  # the discs just burned aren't blank any more
                self._changed()
                if not self._wait_for_disc():
                    break
        self._finish_run(results, skipped, copies, ruined)

    def _drive(self, drive_id: str):
        """The burner with this id, as last seen (or a stand-in, if it's gone from the list)."""
        with self._lock:
            found = next((d for d in self._drives if d.id == drive_id), None)
        return found or Drive(id=drive_id, name=drive_id, media="blank")

    def _round_drives(self, drive_id: str, left: int) -> list:
        """Burning on every burner: the ones with a blank disc the music fits on, up to the copies
        left, the one the last disc went into first."""
        self._refresh_drives()
        with self._lock:
            drives = [d for d in self._burners() if d.media == "blank" and not self._too_small(d)]
        drives.sort(key=lambda d: d.id != drive_id)
        return drives[:left]

    def _reads_back(self, mode: str) -> bool:
        """Whether BurnIT reads the disc back after burning it: where the burning tool doesn't
        check it itself, and only music CDs (MP3 CDs by their files), not disc images."""
        return bool(self._settings.get("verify")) and not self._engines.burner.verifies_itself and mode != "iso"

    def _burn_round(self, drives: list, items: list[BurnItem], mode: str, label: str, burn_log: BurnLog,
                    cancel: threading.Event, last: bool) -> list[tuple]:
        """Burn a copy in each of these burners at once (one burner: just that one, here)."""
        with self._lock:
            check = self._reads_back(mode)
            slots = [{"drive": d.id, "name": d.name, "maker": d.maker, "speed": self._speed_for(d)["speed"],
                      "step": "burn", "written": 0.0, "percent": 0, "started": None, "eta": None, "check": check}
                     for d in drives]
            self._burn["burners"] = slots
            self._burning_on = (drives[0].name, drives[0].maker)
        if len(drives) == 1:
            return [self._burn_copy(slots[0], items, mode, label, burn_log, cancel, last)]
        outcomes: list[tuple] = [("failed", EngineError("burn", "The burn stopped unexpectedly."), False, s)
                                 for s in slots]

        def one(index: int) -> None:
            try:
                outcomes[index] = self._burn_copy(slots[index], items, mode, label, burn_log, cancel, last, tag=True)
            except Exception as e:  # never leave the other burner waiting on this one
                burn_log.write(traceback.format_exc().rstrip())
                outcomes[index] = ("failed", EngineError("burn", f"The burn stopped unexpectedly ({type(e).__name__})."),
                                   False, slots[index])
            if outcomes[index][0] == "failed":  # the Burning screen follows the burners still going
                with self._lock:
                    slots[index]["failed"] = True
                    self._merge_burners()
                self._changed()

        threads = [self._background(one, i) for i in range(len(drives))]
        for thread in threads:
            thread.join()
        return outcomes

    def _wipe(self, drive_id: str, burn_log: BurnLog, cancel: threading.Event) -> tuple:
        """Quick-erase the CD-RW in the drive. Returns ("wiped",) with it blank and in the drive,
        ("reinsert",) when it came out (a Mac's drutil pushes it out: the window asks for it back,
        and _wait_for_disc waits) or turned out too small for the music (it's ejected, and the
        window asks for another), ("cancelled", False) or ("failed", EngineError, False)."""
        burn_log.step("Wiping the CD-RW")
        try:
            self._engines.burner.erase(drive_id, lambda f: self._set_burn(percent=int(100 * f)), cancel,
                                       log=burn_log.tool)
        except Cancelled:
            return ("cancelled", False)
        except EngineError as e:
            return ("failed", e, False)
        self._refresh_drives()
        with self._lock:
            drive = next((d for d in self._drives if d.id == drive_id), None)
            small = ""
            if drive is not None and drive.media == "blank":
                small = self._too_small(drive)  # a used disc's size is only known once it's wiped
                if not small:
                    return ("wiped",)
                self._set_notice(small, "error")
            else:
                self._set_notice("The disc is wiped. Put it back in to burn.")
            self._ask_for_next_disc()
        if small:
            self._eject(drive_id)  # too small: out it comes, for a bigger one
        return ("reinsert",)

    def _end_run(self) -> None:
        """Call with the lock held, as a run's outcome is shown: the next burn is one copy again."""
        self._run, self._copies = None, 1

    def _wait_for_disc(self) -> bool:
        """Between copies, with the window asking for the next blank disc (_ask_for_next_disc):
        wait for it. False if the copies were stopped."""
        while not self._disc_ready.wait(0.5):
            if self._closing.is_set():
                return False
        with self._lock:
            return not self._run.get("stop")

    def _ask_for_next_disc(self) -> None:
        """Call with the lock held. The disc watcher, or "Disc's in", carries on (see _disc_in)."""
        self._run["waiting"] = True
        self._disc_ready.clear()
        self._phase, self._burn, self._burning_spans, self._failure = NO_DISC, None, [], None
        self._watch_for_disc()

    def _disc_in(self, drive, erase: bool = False) -> str:
        """Call with the lock held. A blank disc (or a CD-RW to wipe) is in: start burning onto it,
        or carry on with the next copy if a run of copies is waiting for one. If the music won't
        fit on it, say so instead, as overfilling the disc does."""
        run = self._run
        too_small = "" if erase else self._too_small(drive)
        if too_small:
            self._set_notice(too_small, "error")
            if run is None or not run.get("waiting"):
                self._phase, self._burn = IDLE, None  # back to the tracks, which show it's too long
            return "too_small"
        if run is None or not run.get("waiting"):
            return self._begin(drive, erase=erase)
        run.update(waiting=False, wipe=drive.id if erase else "")
        self._phase = BURNING
        self._burn_cancel.clear()
        self._burning_on = (drive.name, drive.maker)
        self._burn = self._new_burn(drive, "erase" if erase else "burn")
        self._burn["total"] = run.get("total", 0.0)  # none yet: a CD-RW wiped first went back in
        self._burning_spans = list(run.get("spans", []))
        self._disc_ready.set()
        return "burning"

    def _burn_copy(self, slot: dict, items: list[BurnItem], mode: str, label: str, burn_log: BurnLog,
                   cancel: threading.Event, last: bool, tag: bool = False) -> tuple:
        """Burn one disc in the burner slot describes, then check it if asked. slot is that
        burner's part of the Burning screen (see _merge_burners). tag: other burners are burning
        too, so its lines in the log say which burner they're from.

        Returns ("done", speed, checked, why not checked), ("cancelled", whether the disc is
        ruined) or ("failed", EngineError, whether it burned but didn't read back, slot)."""
        drive_id, speed = slot["drive"], slot["speed"]
        burner = self._engines.burner
        verify = bool(self._settings.get("verify"))
        eject = bool(self._settings.get("eject")) or not last  # between copies it always comes out
        check_after = self._reads_back(mode)  # then the disc stays in until it's checked
        where = f"{drive_id}: " if tag else ""
        tool = (lambda line: burn_log.tool(f"[{drive_id}] {line}")) if tag else burn_log.tool
        burn_log.step(f"{where}Burning at speed {speed}")
        with self._lock:
            total = self._burn["total"] if self._burn else 0.0
            slot.update(step="burn", written=0.0, percent=0, started=time.monotonic(),
                        eta=total / SPEED_FACTOR.get(speed, 16), check=check_after)
            if self._run and self._run.get("started") is None:
                self._run["started"] = slot["started"]
            self._merge_burners()
        self._changed()

        def progress(fraction: float) -> None:
            with self._lock:
                if self._burn is None:
                    return
                slot["written"] = max(slot["written"], min(float(fraction), 1.0) * total)
                slot["percent"] = int(100 * slot["written"] / total) if total else 100
                elapsed = time.monotonic() - slot["started"]
                remaining = total - slot["written"]
                if slot["written"] > 0.02 * total and elapsed > 0:
                    slot["eta"] = remaining * elapsed / slot["written"]  # based on the real pace so far
                else:
                    slot["eta"] = remaining / SPEED_FACTOR.get(speed, 16)
                self._merge_burners()
            self._changed()

        def move_to(step: str) -> None:
            with self._lock:
                slot.update(step=step, percent=100, written=total, eta=0.0)
                self._merge_burners()
            self._changed()

        try:
            burner.burn(drive_id, items, mode, speed, verify, eject and not check_after, label, progress, cancel,
                        log=tool, cd_text=self._writes_cd_text(mode))
        except Cancelled:
            return ("cancelled", True)
        except EngineError as e:
            return ("failed", e, e.kind == "verify", slot)  # verify: a burner that checks as it burns
        except Exception as e:
            burn_log.write(traceback.format_exc().rstrip())
            return ("failed", EngineError("burn", f"The burn stopped unexpectedly ({type(e).__name__})."), False, slot)

        # Finalise (the burning tool has closed the disc by now: this is a moment to say so).
        burn_log.step(f"{where}Finishing")
        move_to("finalise")
        time.sleep(0.6)

        # Check the disc reads back, where the burning tool didn't do that itself.
        checked = verify and burner.verifies_itself
        unchecked = "BurnIT can only check music CDs." if verify and mode == "iso" and not checked else ""
        if check_after:
            burn_log.step(f"{where}Checking the disc")
            move_to("verify")
            expected = [pcm_seconds(i.path) or capacity.track_length(i.duration, mode) for i in items] \
                if mode == "audio" else []
            files = [(Path(i.path).name, Path(i.path).stat().st_size) for i in items] if mode == "mp3" else []
            try:
                self._engines.reader.check(drive_id, expected, files, mode, cancel, log=tool)
                checked = True
                burn_log.write(f"{where}The disc reads back properly.")
            except Cancelled:
                unchecked = "The check was stopped before it finished."
            except EngineError as e:
                if e.kind == "verify":
                    if eject:
                        self._eject(drive_id)
                    return ("failed", e, True, slot)
                unchecked = e.message
            except Exception:
                burn_log.write(traceback.format_exc().rstrip())
                unchecked = "Something went wrong while checking it."
            if unchecked:
                burn_log.write(f"{where}Not checked: {unchecked}")
            if eject:
                self._eject(drive_id)
        move_to("done")
        return ("done", speed, checked, unchecked)

    def _merge_burners(self) -> None:
        """Call with the lock held. The Burning screen follows the burner that's furthest behind;
        burning on several at once, each one's own progress is in burn["burners"] too."""
        b = self._burn
        slots = (b or {}).get("burners") or []
        if not slots:
            return
        going = [x for x in slots if not x.get("failed")] or slots  # one that failed has stopped
        behind = min(going, key=lambda x: (STEP_ORDER.get(x["step"], 0), x["written"]))
        step = behind["step"] if behind["step"] != "done" else "verify" if behind["check"] else "finalise"
        b.update(step=step, written=behind["written"], percent=behind["percent"], speed=behind["speed"],
                 drive=behind["drive"], check=any(x["check"] for x in slots),
                 eta=max((x["eta"] or 0.0) for x in going) if any(x["eta"] is not None for x in going) else None,
                 started=min((x["started"] for x in slots if x["started"] is not None), default=b.get("started")))

    def _finish_run(self, results: list[tuple[str, bool, str]], skipped: int, copies: int,
                    ruined: bool | None) -> None:
        """The run of copies is over: show what was burned (or, with nothing burned, go back)."""
        with self._lock:
            quiet = bool(self._run and self._run.get("quiet"))
        if not results:
            if ruined is not None:
                self._finish_cancel(ruined)
                return
            self._note("== Stopped: no copies were burned")
            self._refresh_drives()
            with self._lock:
                if self._phase in (BURNING, NO_DISC, BURN_FAILED):
                    self._phase = IDLE
                self._burn, self._failure, self._burning_spans, self._image = None, None, [], None
                self._set_notice("Stopped. No copies were burned.")
                self._end_run()
            self._changed()
            return
        speed = results[-1][0]
        checked = all(r[1] for r in results)
        unchecked = next((r[2] for r in results if r[2]), "")
        stopped = len(results) + skipped < copies
        if stopped:
            self._note(f"== Stopped after {len(results)} of {copies} copies")
        self._finish_done(speed, checked, unchecked, copies=len(results), wanted=copies, skipped=skipped,
                          quiet=quiet)
        if ruined:
            self._notify("Stopped. The disc in the drive can’t be used now, so grab a fresh one next time.")

    def _convert(self, tracks: list[Track], mode: str, label: str, work: Path, cancel) -> list[BurnItem]:
        fmt = self._engines.burner.audio_format
        level = bool(self._settings.get("level_volume"))
        # macOS names an MP3 disc after the folder it's burnt from.
        folder = work / (file_name(label, 32) if mode == "mp3" else "disc")
        folder.mkdir(parents=True, exist_ok=True)
        width = 3 if len(tracks) > 99 else 2  # so "100" sorts after "99", not after "10"
        done = itertools.count(1)
        abort = threading.Event()

        def one(n: int, t: Track) -> BurnItem:
            if abort.is_set():
                raise Cancelled()
            src = self._cache.path(t.key)
            if not src.is_file():
                raise EngineError("burn", f"The audio for “{t.title}” has gone missing. Remove it and add it again.")
            meta = self._cache.meta(t.key)
            if level and "lufs" not in meta:
                meta.update(self._ffmpeg.measure(src, abort) or {})
                self._cache.save_meta(t.key, meta)
            gain = gain_for(meta) if level else 0.0
            if mode == "mp3":
                dest = folder / f"{n:0{width}d} {file_name(t.title, 48)}.mp3"
                self._ffmpeg.to_mp3(src, dest, t.title, t.artist, n, label, gain, t.duration, cancel=abort)
            else:
                ext = {"wav": "wav", "aiff": "aiff", "raw": "pcm"}[fmt]
                dest = folder / f"{n:0{width}d}.{ext}"
                self._ffmpeg.to_cd_audio(src, dest, fmt, gain, t.duration, cancel=abort)
            count = next(done)
            self._set_burn(converted=count, percent=int(100 * count / len(tracks)))
            return BurnItem(t.id, t.duration, dest, t.title, t.artist)

        # A few at a time: each ffmpeg uses one core, and slow disks don't like more.
        workers = max(1, min(4, (os.cpu_count() or 2) - 1))
        stop = threading.Event()  # set if one fails, so the others stop early

        def relay() -> None:  # the user's Cancel stops the conversions too
            while not stop.is_set():
                if cancel.wait(0.2):
                    abort.set()
                    return

        threading.Thread(target=relay, daemon=True).start()
        try:
            with concurrent.futures.ThreadPoolExecutor(workers) as pool:
                futures = [pool.submit(one, n, t) for n, t in enumerate(tracks, 1)]
                concurrent.futures.wait(futures, return_when=concurrent.futures.FIRST_EXCEPTION)
                if any(f.done() and f.exception() for f in futures):
                    abort.set()
                    for f in futures:
                        f.cancel()
                concurrent.futures.wait(futures)
        finally:
            stop.set()
        errors = [f.exception() for f in futures if not f.cancelled() and f.exception()]
        real = next((e for e in errors if isinstance(e, EngineError)), None)
        if real is not None:
            raise real
        if errors or any(f.cancelled() for f in futures):
            raise Cancelled()
        return [f.result() for f in futures]

    def _eject(self, drive_id: str) -> None:
        try:
            self._engines.burner.eject(drive_id)
        except Exception:  # the disc is done either way; it just stays in the drive
            log.exception("couldn't eject the disc")
            self._note(traceback.format_exc().rstrip())

    def _finish_done(self, speed: str, checked: bool = False, unchecked: str = "", copies: int = 1, wanted: int = 1,
                     skipped: int = 0, quiet: bool = False) -> None:
        """Save the disc to the library and show it. quiet: the run of copies was left (dismissed)
        part way, so it's saved but the window stays where the person went."""
        self._note("== Done" + (f": {copies} of {wanted} copies" if wanted > 1 else ""))
        with self._lock:
            written = [t for t in self._disc.tracks if t.id in set(self._burning_ids)]
            tracks = [library_track(t) for t in written]
            disc, name, mode, cover = self._disc, self._disc.name, self._disc.mode, self._disc.cover
            run = self._run or {}
            total = run.get("total") or (self._burn["total"] if self._burn else 0.0)
            started = run.get("started") or (self._burn or {}).get("started") or time.monotonic()
            took = time.monotonic() - started
            job = run.get("image")
        if job is not None:  # a disc image isn't music: it doesn't go in the library
            entry_id, saved, name, mode, total = uuid.uuid4().hex[:10], True, job["name"], "iso", job["seconds"]
            cover = ""
            tracks = [{"title": job["name"], "artist": f"Disc image · {image.megabytes(job['bytes'])}",
                       "duration": job["seconds"], "color": 0}]
            written = []
        else:
            try:  # one saved for later becomes the disc burned
                entry_id = self._keep_as(disc.id)
                cover = self._carry_cover(disc.id, entry_id, cover)
                entry_id = self._library.put(entry_id, name, mode, tracks, total, burned=True, cover=cover)["id"]
                saved = True
                with self._lock:
                    if self._disc is disc:
                        disc.id = entry_id  # its cover is drawn as the burned one's
            except Exception:  # a full disk, say: the CD is fine, so say so and keep the audio for another go
                log.exception("saving the disc to the library failed")
                self._note("Couldn’t save the disc to the library: " + traceback.format_exc().strip().splitlines()[-1])
                entry_id, saved, cover = uuid.uuid4().hex[:10], False, ""
        if saved and job is None and not self._settings.get("keep_audio"):
            # Downloads can come back, and so can files still on this computer. Copies of a CD,
            # or of a file that's gone (a USB stick taken out, say), can't.
            gone = [t for t in written if t.source == "disc" or (t.source == "file" and not is_file(t.path))]
            kept = {t.key for t in gone}
            with self._lock:
                kept.update(*self._exporting)  # a folder or disc image being saved still needs these
            for t in written:
                if t.key not in kept:
                    self._cache.remove(t.key)
            with self._lock:
                self._audio_keys = self._cache.keys()
                for t in written:
                    if t.key not in kept and t.status == READY:
                        t.status = SAVED
        self._refresh_drives()  # the disc just burned isn't blank any more, by the time it says so
        with self._lock:
            if not saved:
                self._set_notice("The disc is fine, but BurnIT couldn’t save it to your library. "
                                 "Is the computer’s disk full?", "error")
            self._done = {
                "id": entry_id, "name": name, "mode": mode, "count": len(tracks),
                "total": total, "took": took, "speed": speed, "tracks": tracks,
                "colors": [t["color"] for t in tracks[:4]], "cover": cover,
                "checked": checked,  # the disc was read back after burning, and it was fine
                "unchecked": unchecked,  # why it wasn't, when the setting asked for it
                "copies": copies, "wanted": wanted, "skipped": skipped,
            }
            self._failure = None
            self._end_run()
            if quiet:
                self._done = None
                self._set_notice(f"Stopped after {copies} of {wanted} copies."
                                 + ("" if job is not None else " It’s saved in your library."))
            else:
                self._phase = DONE
            self._burn, self._burning_spans = None, []
        self._changed()

    def _note(self, text: str) -> None:
        with self._lock:
            burn_log = self._burn_log
        if burn_log is not None:
            burn_log.write(text)

    def _finish_cancel(self, ruined: bool) -> None:
        self._note(f"== Cancelled{' (the disc can’t be used now)' if ruined else ' (the disc wasn’t touched)'}")
        self._refresh_drives()
        with self._lock:
            self._phase, self._burn, self._image = IDLE, None, None
            self._burning_spans = []
        if ruined:
            self._notify("Burn stopped. That CD-R can’t be used now, so grab a fresh one.")
        else:
            self._notify("Burn cancelled. The disc wasn’t touched.")

    def _finish_failure(self, error: EngineError, before_burn: bool = False, after_burn: bool = False,
                        slot: dict | None = None) -> None:
        """after_burn: it burned all the way, but the disc doesn't read back properly. slot: the
        burner it happened in, burning copies (see _burn_round)."""
        when = " before the laser came on" if before_burn else (" checking the disc" if after_burn else "")
        with self._lock:
            several = slot is not None and len((self._burn or {}).get("burners") or []) > 1
        self._note(f"== Failed{when}{' in ' + slot['drive'] if several else ''}: {error.message}")
        self._refresh_drives()  # the ruined disc isn't blank any more, by the time the window says so
        with self._lock:
            b = slot or self._burn or {}
            if slot:
                self._burning_on = (slot["name"], slot["maker"])  # Try again picks a speed for this burner
            self._slow_down(self._burning_on, b, "this drive")
            written, total = b.get("written", 0.0), (self._burn or {}).get("total", 0.0)
            number = len(self._burning_spans)
            for n, (_tid, _key, _start, end) in enumerate(self._burning_spans, 1):
                if written < end:
                    number = n
                    break
            self._failure = {
                "percent": int(100 * written / total) if total else 0,
                "track_number": number,
                "written": written,
                "total": total,
                "speed": b.get("speed"),
                "drive": b.get("drive"),
                "message": error.message,
                "before_burn": before_burn,
                "after_burn": after_burn,
                "copy": (self._run or {}).get("copy", 1),
                "copies": (self._run or {}).get("copies", 1),
            }
            self._phase, self._burn = BURN_FAILED, None
            self._burning_spans = []
        self._changed()

    def _slow_down(self, on: tuple[str, str], b: dict, which: str) -> None:
        """Call with the lock held. A burn failed in b (the burn, or a burner's slot): too fast for
        this drive, or these discs, perhaps, so next time it starts a step slower."""
        if b.get("step") in ("burn", "finalise", "verify") and b.get("speed"):
            self._speeds.failed(*on, b["speed"])
            after = self._speeds.advice(*on, self._settings.get("burn_speed"))["speed"]
            self._note(f"Next time {which} starts at speed {after}.")

    def _run_setup(self) -> None:
        with self._lock:
            if self._tools_busy:
                return
            self._tools_busy = True
        self._run_tools("install", False, True)

    def _run_tools(self, action: str, quiet: bool = False, claimed: bool = False) -> None:
        if not claimed:
            with self._lock:
                if self._tools_busy:
                    return
                self._tools_busy = True

        def progress(items: list[dict]) -> None:
            with self._lock:
                self._tools = items
            self._changed()

        changed = False
        try:
            if action == "install":
                self._engines.tools.install(progress)
            else:
                changed = self._engines.tools.update(progress)
        except Exception as e:  # anything unforeseen too: the setup screen is never left waiting
            if not isinstance(e, EngineError):
                log.exception("the tools couldn't be set up")
            with self._lock:
                self._tools = self._engines.tools.status()
            if not quiet:
                self._notify(e.message if isinstance(e, EngineError) else f"Setup stopped: {e}. Try again.", "error")
            else:
                self._changed()
            return
        finally:
            with self._lock:
                self._tools_busy = False

        with self._lock:
            self._tools = self._engines.tools.status()
        if action == "install":
            self._settings.set("setup_done", True)
            with self._lock:
                self._setup_complete = True
                still_on_setup = self._phase == SETUP
            if still_on_setup:
                self._changed()
            else:
                self._notify("All set: the download engine is ready.")
        elif changed or not quiet:
            self._notify("Download engine updated." if changed else "The download engine is up to date.")
        else:
            self._changed()

    # ------------------------------------------------------------------ helpers

    def _tools_ready(self) -> bool:
        ready = getattr(self._engines.tools, "ready", None)
        return ready() if callable(ready) else True

    def _set_burn(self, **changes) -> None:
        with self._lock:
            if self._burn is not None:
                self._burn.update(changes)
        self._changed()

    def _fail(self, track_id: str, error: EngineError) -> None:
        with self._lock:
            track = self._find(track_id)
            if track is None:
                return
            if error.info is not None and (not track.title or track.title == track.url):
                track.title, track.artist = error.info.title, error.info.artist
                track.duration = track.duration or float(error.info.duration or 0)
                track.key = track.key or error.info.key
            track.status, track.progress = ERROR, 0.0
            track.error_kind, track.error = error.kind, error.message
        self._changed()

    @staticmethod
    def _apply(track: Track, info: TrackInfo) -> None:
        track.url, track.title, track.artist = info.url, info.title, info.artist
        track.duration = float(info.duration)
        track.key = info.key or track.key
        track.status, track.progress, track.error_kind, track.error = QUEUED, 0.0, "", ""

    def _next_color(self) -> int:
        return next(self._colors) % PALETTE_SIZE

    def _find(self, track_id: str) -> Track | None:
        return next((t for t in self._disc.tracks if t.id == track_id), None)

    def _summary(self) -> dict:
        return capacity.summarize(self._disc.tracks, self._disc.mode, self._settings.get("disc_minutes"),
                                  self._disc_seconds())

    def _disc_seconds(self, drive=None) -> float | None:
        """Call with the lock held. What the blank disc in the drive holds, if it said: by default
        the burner picked (burning on every burner, the smallest blank disc among them)."""
        drives = [drive] if drive is not None else self._burners()
        held = [d.capacity for d in drives if d.media == "blank" and d.capacity]
        return min(held) if held else None

    def _too_small(self, drive) -> str:
        """Call with the lock held. Why these tracks won't fit the blank disc that went in, or ""."""
        holds = self._disc_seconds(drive)
        if self._image is not None:
            need = self._image["seconds"]
            if holds is None or need <= holds:
                return ""
            return (f"“{self._image['name']}” is {image.megabytes(self._image['bytes'])}, and the blank disc in the "
                    f"drive holds {image.megabytes(holds * image.SECTORS_PER_SECOND * image.DATA_SECTOR)}. "
                    "Put in a bigger disc.")
        if holds is None:
            return ""
        mode = self._disc.mode
        fit = capacity.summarize(self._disc.tracks, mode, self._settings.get("disc_minutes"), holds)
        if not fit["over"] or fit["too_many"]:
            return ""
        if mode == "mp3":
            return (f"The blank disc in the drive holds {image.megabytes(fit['capacity_mb'] * 2**20)}, but these "
                    f"tracks need {image.megabytes(fit['used_mb'] * 2**20)}. Remove a few, or put in a bigger disc.")
        return (f"The blank disc in the drive holds {fmt_length(holds)}, but these tracks need "
                f"{fmt_length(fit['used'])}. Remove a few, put in a longer disc, or switch to MP3 CD.")

    def _why_not_burnable(self, ready: list[Track], mode: str) -> tuple[str, str] | None:
        """Call with the lock held, once every track is in. None if the burn can go ahead, else
        (the phase to go to, a message for the window or "")."""
        if not ready:
            if any(t.status == ERROR for t in self._disc.tracks):
                return DOWNLOAD_PROBLEMS, ""  # everything left failed: show what went wrong
            return IDLE, "There’s nothing left to burn, so the disc wasn’t touched."
        fit = capacity.summarize(ready, mode, self._settings.get("disc_minutes"), self._disc_seconds())
        if fit["too_many"]:
            return IDLE, ("Now that every link has been read, that’s more than 99 tracks, the most an audio CD "
                          "holds, so nothing was burned. Remove a few, or switch to MP3 CD.")
        if fit["over"] and fit["from_disc"]:
            need, holds = ((image.megabytes(fit["used_mb"] * 2**20), image.megabytes(fit["capacity_mb"] * 2**20))
                           if mode == "mp3" else (fmt_length(fit["used"]), fmt_length(fit["capacity"])))
            return IDLE, (f"Now that every link has been read, these tracks need {need}, and the blank disc in "
                          f"the drive holds {holds}, so nothing was burned. Remove a few, put in a "
                          + ("bigger disc." if mode == "mp3" else "longer disc, or switch to MP3 CD."))
        if fit["over"]:
            return IDLE, ("Now that every link has been read, these tracks don’t fit on one disc, so nothing was "
                          "burned. Remove a few" + (", or switch to MP3 CD." if mode == "audio" else "."))
        return None

    def _background(self, target, *args) -> threading.Thread:
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        return thread

    def _changed(self) -> None:
        # Under the lock, so the snapshot taken last is the one sent last: else one thread's
        # older snapshot could be sent after another's newer one, and the window would show it.
        # (The publisher never calls back in here, so this can't deadlock.)
        with self._lock:
            self._publish(self.snapshot())

    def _notify(self, text: str, tone: str = "info") -> None:
        with self._lock:
            self._set_notice(text, tone)
        self._changed()

    def _set_notice(self, text: str, tone: str = "info") -> None:
        """Call with the lock held. The message the window shows next (see _notify)."""
        self._notice = {"id": next(self._notice_ids), "tone": tone, "text": text}

