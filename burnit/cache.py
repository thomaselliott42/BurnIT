"""Downloaded audio, one file per song, named after its key (a YouTube video's id, say).

Lossy downloads are kept as they came (an Opus .webm, an AAC .m4a, an .mp3); anything
lossless, like a song copied off a CD, is FLAC. See Ffmpeg.store. A key's loudness and
length sit next to its audio, in <key>.json.

A song's picture (a YouTube video's thumbnail, or a music file's artwork) is art/<key>.jpg.
It stays when the audio goes after a burn: a disc in the library still shows its songs' covers.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from .storage import read_json, write_json

KEY = re.compile(r"^[A-Za-z0-9_-]{3,64}$")

ART_SIZE = 720  # a song's picture, across

# What a song's audio can be kept as, and what it's served as.
AUDIO = {".flac": "audio/flac", ".webm": "audio/webm", ".m4a": "audio/mp4", ".mp3": "audio/mpeg"}


def valid_key(key: str) -> bool:
    return bool(KEY.match(key or ""))


class AudioCache:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.clips = self.folder / "clips"
        self.work = self.folder / "work"
        self.play = self.folder / "play"  # copies for a window that can't play a song's own format
        self.pictures = self.folder / "art"
        self.tidy()

    def tidy(self) -> None:
        """Half-written files left by a crash or a forced quit, and the in-between ones (see
        scratch_dir). Only one BurnIT runs at a time (see instance.py), so none of these is still
        being written."""
        for p in [*self.folder.glob("*.part"), *self.pictures.glob("*.part.jpg")]:
            try:
                p.unlink()
            except OSError:
                pass
        shutil.rmtree(self.play, ignore_errors=True)
        shutil.rmtree(self.work, ignore_errors=True)

    def path(self, key: str) -> Path:
        """Where a song's audio is. If it isn't there yet, where it would be as FLAC."""
        if not valid_key(key):
            raise ValueError(f"bad audio key: {key!r}")
        found = [p for p in (self.folder / f"{key}{ext}" for ext in AUDIO) if p.is_file()]
        if len(found) > 1:  # never left like this on purpose: the newest is the one
            found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return found[0] if found else self.folder / f"{key}.flac"

    def new_path(self, key: str) -> Path:
        """Where to put a song's audio: Ffmpeg.store swaps in the extension it ends up with."""
        if not valid_key(key):
            raise ValueError(f"bad audio key: {key!r}")
        return self.folder / f"{key}.flac"

    def settle(self, key: str) -> None:
        """Once a song's new audio is in, any older copy of it in another format goes."""
        keep = self.path(key)
        for ext in AUDIO:
            other = self.folder / f"{key}{ext}"
            if other != keep:
                try:
                    other.unlink()
                except OSError:
                    pass

    def has(self, key: str) -> bool:
        return valid_key(key) and self.path(key).is_file()

    def _audio_files(self) -> list[Path]:
        try:
            return [p for p in self.folder.iterdir() if p.suffix in AUDIO and valid_key(p.stem) and p.is_file()]
        except OSError:
            return []

    def keys(self) -> set[str]:
        return {p.stem for p in self._audio_files()}

    def art(self, key: str) -> Path:
        """Where a song's picture goes."""
        if not valid_key(key):
            raise ValueError(f"bad audio key: {key!r}")
        return self.pictures / f"{key}.jpg"

    def art_keys(self) -> set[str]:
        """The songs that have a picture."""
        try:
            return {p.stem for p in self.pictures.iterdir() if p.suffix == ".jpg" and valid_key(p.stem)}
        except OSError:
            return set()

    def playable(self, key: str, ext: str) -> Path:
        """Where a copy of a song in a format the window can play goes (see server.py)."""
        return self.play / f"{self.path(key).stem}{ext}"

    def meta(self, key: str) -> dict:
        """What's known about a cached track: loudness (lufs, peak) and duration."""
        if not valid_key(key):
            return {}
        data = read_json(self.folder / f"{key}.json", {})
        return data if isinstance(data, dict) else {}

    def save_meta(self, key: str, meta: dict) -> None:
        if valid_key(key):
            write_json(self.folder / f"{key}.json", meta)

    def clip(self, key: str) -> Path:
        return self.clips / f"{self.path(key).stem}.wav"

    def remove(self, key: str) -> None:
        if not valid_key(key):
            return
        for p in (*(self.folder / f"{key}{ext}" for ext in AUDIO), self.clips / f"{key}.wav",
                  self.folder / f"{key}.json", self.play / f"{key}.flac", self.play / f"{key}.wav"):
            try:
                p.unlink()
            except OSError:
                pass

    def size(self) -> int:
        total = 0
        for p in self._audio_files():
            try:
                total += p.stat().st_size
            except OSError:
                pass
        return total

    def clear(self, keep: set[str] = frozenset(), keep_art: set[str] = frozenset()) -> int:
        """Delete everything except the keys in `keep`, and the pictures of those in `keep_art`
        as well. Returns the bytes freed."""
        freed = 0
        for key in self.art_keys() - set(keep) - set(keep_art):
            try:
                p = self.art(key)
                freed += p.stat().st_size
                p.unlink()
            except OSError:
                pass
        for p in self._audio_files():
            if p.stem in keep:
                continue
            try:
                freed += p.stat().st_size
                p.unlink()
            except OSError:
                pass
            try:
                (self.folder / f"{p.stem}.json").unlink()
            except OSError:
                pass
        shutil.rmtree(self.clips, ignore_errors=True)
        shutil.rmtree(self.work, ignore_errors=True)
        self.tidy()  # and the play copies
        return freed

    def scratch_dir(self, name: str) -> Path:
        """A fresh folder for in-between files (downloads in progress, converted tracks)."""
        folder = self.work / name
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        return folder
