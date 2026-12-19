"""The real download engine: yt-dlp (run as its own program) plus ffmpeg.

yt-dlp is run as a separate process rather than imported, so it can be updated on its own
(YouTube changes often) and a stuck download can always be stopped.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ..audio import Ffmpeg
from ..cache import ART_SIZE
from ..procs import group_kwargs, run_tool, stop_tree
from . import Cancelled, EngineError, TrackInfo
from .alternatives import Candidate, choose, queries
from .tools import fetch

PROGRESS = "BURNIT"
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
# A video's thumbnails, best first: 1280×720 (not every video has one), then 480×360 (16:9 in black bars).
THUMBNAILS = ("https://i.ytimg.com/vi/{id}/maxresdefault.jpg", "https://i.ytimg.com/vi/{id}/hqdefault.jpg")
MAX_PLAYLIST = 300  # songs taken from one playlist link
UNAVAILABLE_TITLES = {"[private video]", "[deleted video]", "[unavailable video]"}


def is_playlist_link(url: str) -> bool:
    """A link to a playlist page. A watch link that also mentions a list (copied while a
    playlist or Mix was playing) means just that one song."""
    parts = urlparse(url)
    query = parse_qs(parts.query)
    return "list" in query and "v" not in query and not parts.netloc.lower().endswith("youtu.be")


def video_id(url: str) -> str:
    parts = urlparse(url)
    if parts.netloc.lower().endswith("youtu.be"):
        return parts.path.strip("/").split("/")[0]
    q = parse_qs(parts.query)
    if "v" in q:
        return q["v"][0]
    m = re.match(r"^/(?:shorts|live|embed)/([^/?#]+)", parts.path)
    return m.group(1) if m else ""


def clean_artist(name: str) -> str:
    name = re.sub(r"\s*-\s*Topic$", "", name or "").strip()
    return re.sub(r"(?<=[a-z])VEVO$", "", name).strip()


def info_from(entry: dict) -> TrackInfo | None:
    vid = str(entry.get("id") or "")
    raw_title = str(entry.get("title") or "")
    if not vid or raw_title.lower() in UNAVAILABLE_TITLES:
        return None
    url = entry.get("webpage_url") or ""
    if not str(url).startswith("http"):
        url = f"https://www.youtube.com/watch?v={vid}"
    title = str(entry.get("track") or raw_title or vid)
    artist = clean_artist(str(entry.get("artist") or entry.get("creator") or entry.get("channel")
                              or entry.get("uploader") or ""))
    try:
        duration = float(entry.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    return TrackInfo(url=str(url), title=title, artist=artist, duration=duration, key=safe_key(vid))


def safe_key(vid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", vid)[:64] or "unknown"


def classify_error(text: str) -> tuple[str, str]:
    """Turn yt-dlp's error output into one of the app's problem kinds and a plain message."""
    low = text.lower()
    rules = [
        (("private video",), "private", "This video is private, so only its owner can play it."),
        (("not available in your country", "blocked it in your country", "geo restrict", "geo-restrict",
          "not made this video available in your country"),
         "region", "This upload isn’t available in your country."),
        (("confirm your age", "age-restricted", "age restricted", "inappropriate for some users"),
         "unavailable", "YouTube wants a sign-in for this one because of its age rating."),
        (("not a bot", "sign in to confirm"),
         "engine", "YouTube asked for a “not a robot” check. Wait a little, update the download engine, then retry."),
        (("members-only", "join this channel", "members only"), "unavailable", "This is a members-only video."),
        (("premieres in", "live event will begin", "this live event"), "unavailable", "This video isn’t out yet."),
        (("is offline", "live stream recording is not available"), "unavailable", "This stream recording isn’t available."),
        (("http error 429", "too many requests"), "network", "YouTube is limiting downloads right now. Wait a few minutes, then retry."),
        (("requested format is not available",), "engine", "YouTube changed something. Update the download engine, then retry."),
        (("video unavailable", "has been removed", "been terminated", "no longer available", "does not exist",
          "is not available", "copyright claim", "unavailable video"),
         "unavailable", "This video isn’t on YouTube any more."),
        (("unable to download webpage", "timed out", "getaddrinfo", "name resolution", "connection reset",
          "network is unreachable", "connection refused", "connection aborted", "remote end closed",
          "ssl", "certificate", "urlopen error", "read timed out", "incomplete read"),
         "network", "The connection dropped. Check you’re online, then retry."),
        (("requested format is not available", "nsig", "signature", "n challenge", "js runtime", "jsc",
          "player response", "unable to extract", "precondition", "ejs"),
         "engine", "YouTube changed something. Update the download engine, then retry."),
    ]
    for needles, kind, message in rules:
        if any(n in low for n in needles):
            return kind, message
    return "unavailable", "This link couldn’t be downloaded."


class YtDlp:
    """Reads links, finds other copies and downloads audio. Implements Resolver and Downloader."""

    def __init__(self, tools, ffmpeg: Ffmpeg, work_dir: Path):
        self._tools = tools
        self._ffmpeg = ffmpeg
        self._work = Path(work_dir)

    # ------------------------------------------------------------------ running yt-dlp

    def _cmd(self, *args: str) -> list[str]:
        exe = self._tools.ytdlp
        if not exe.is_file():
            raise EngineError("engine", "The download engine isn’t set up yet. Open Settings and choose “Check for updates now”.")
        cmd = [str(exe), "--ignore-config", "--cache-dir", str(self._tools.cache_dir),
               "--socket-timeout", "20", "--retries", "3"]
        deno = self._tools.deno
        if deno.is_file():
            cmd += ["--js-runtimes", f"deno:{deno}"]
        if self._ffmpeg.exe:
            cmd += ["--ffmpeg-location", self._ffmpeg.exe]
        return cmd + list(args)

    def _env(self) -> dict:
        env = dict(os.environ)
        env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", NO_COLOR="1")
        # yt-dlp unpacks itself into a temporary folder each time it starts, and one that's
        # stopped can't tidy it away (on Windows): so it's one of ours, cleared at each start.
        tmp = self._work / "tmp"
        try:
            tmp.mkdir(parents=True, exist_ok=True)
            env.update(TMP=str(tmp), TEMP=str(tmp), TMPDIR=str(tmp))
        except OSError:
            pass
        return env

    def _json(self, *args: str, timeout: float = 180) -> dict:
        try:
            out = run_tool(self._cmd(*args), timeout=timeout, env=self._env())
        except subprocess.TimeoutExpired as e:
            raise EngineError("network", "YouTube took too long to answer. Retry in a moment.") from e
        except OSError as e:
            raise EngineError("engine", f"The download engine couldn’t start ({e.strerror or e}). Update it in Settings.") from e
        if out.returncode != 0 or not out.stdout.strip():
            kind, message = classify_error(out.stderr)
            raise EngineError(kind, message)
        try:
            return json.loads(out.stdout.strip().splitlines()[-1])
        except ValueError as e:
            raise EngineError("engine", "The download engine gave an answer BurnIT couldn’t read. Update it in Settings.") from e

    # ------------------------------------------------------------------ Resolver

    def resolve(self, url: str) -> list[TrackInfo]:
        # Never more of a playlist than BurnIT takes files in one go: far more than a disc holds.
        args = ["--flat-playlist", "-J", "--playlist-items", f"1:{MAX_PLAYLIST}"]
        if not is_playlist_link(url):
            args.append("--no-playlist")
        data = self._json(*args, "--", url)
        if data.get("_type") == "playlist" or "entries" in data:
            infos = [i for i in (info_from(e) for e in data.get("entries") or [] if isinstance(e, dict)) if i]
            if not infos:
                raise EngineError("unavailable", "That playlist is empty, or all of it is private.")
            return infos
        info = info_from(data)
        if info is None:
            raise EngineError("unavailable", "There’s nothing to download at this link.")
        return [info]

    def find_alternative(self, title: str, artist: str, duration: float, exclude: set[str]) -> TrackInfo:
        seen: set[str] = set()
        for query in queries(title, artist)[:2]:
            data = self._json("--flat-playlist", "-J", "--", f"ytsearch12:{query}", timeout=120)
            candidates = []
            for e in data.get("entries") or []:
                if not isinstance(e, dict) or not e.get("id") or e["id"] in seen:
                    continue
                seen.add(e["id"])
                try:
                    length = float(e.get("duration") or 0)
                except (TypeError, ValueError):
                    length = 0.0
                candidates.append(Candidate(str(e["id"]), str(e.get("title") or ""),
                                            str(e.get("channel") or e.get("uploader") or ""), length))
            best = choose(candidates, title, artist, duration, exclude)
            if best:
                c = best[0]
                return TrackInfo(url=f"https://www.youtube.com/watch?v={c.id}", title=title, artist=artist,
                                 duration=c.duration or duration, key=safe_key(c.id))
        raise EngineError("unavailable", "No other copy turned up (BurnIT skips music videos and live versions). "
                                         "Remove this one, or paste a different link.")

    # ------------------------------------------------------------------ Downloader

    def download(self, info: TrackInfo, dest: Path, progress, cancel: threading.Event) -> dict | None:
        # A folder of its own: two downloads of the same video (a playlist repeating a song
        # already being fetched, say) mustn't tidy away each other's files.
        self._work.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(dir=self._work, prefix=f"dl-{info.key or 'track'}-"))
        try:
            cmd = self._cmd("-f", "bestaudio/best", "--no-playlist", "--newline", "--fixup", "never",
                            "--progress-template", f"download:{PROGRESS} %(progress.downloaded_bytes)s "
                                                   f"%(progress.total_bytes)s %(progress.total_bytes_estimate)s",
                            "-o", str(work / "audio.%(ext)s"), "--", info.url)
            self._run_download(cmd, progress, cancel)
            if cancel.is_set():
                raise Cancelled()
            files = [p for p in work.iterdir() if p.is_file() and p.name.startswith("audio.")
                     and not p.name.endswith((".part", ".ytdl", ".temp"))]
            if not files:
                raise EngineError("unavailable", "The download finished but no audio came with it.")
            source = max(files, key=lambda p: p.stat().st_size)
            length = info.duration or self._ffmpeg.duration(source)
            return self._ffmpeg.store(source, dest, length, lambda f: progress(0.9 + 0.1 * f), cancel)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def artwork(self, info: TrackInfo, dest: Path) -> bool:
        """The video's thumbnail, cut square from the middle: a song uploaded with its album's
        cover shows that, and a music video a frame of it."""
        vid = video_id(info.url)
        if not VIDEO_ID.match(vid):
            return False
        self._work.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(dir=self._work, prefix=f"art-{vid}-"))
        try:
            for i, url in enumerate(THUMBNAILS):
                got = work / f"thumbnail{i}.jpg"
                try:
                    fetch(url.format(id=vid), got, timeout=20)
                    self._ffmpeg.square_picture(got, dest, ART_SIZE, letterboxed=True, whole=True)
                    return True
                except EngineError:
                    continue
            return False
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _run_download(self, cmd: list[str], progress, cancel: threading.Event) -> None:
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    encoding="utf-8", errors="replace", env=self._env(), **group_kwargs())
        except OSError as e:
            raise EngineError("engine", f"The download engine couldn’t start ({e.strerror or e}).") from e
        errors: list[str] = []
        reader = threading.Thread(target=lambda: errors.extend(proc.stderr), daemon=True)
        reader.start()

        def stop_on_cancel() -> None:  # yt-dlp can go quiet for a while (reading the page, a slow network)
            while proc.poll() is None:
                if cancel.wait(0.25):
                    stop_tree(proc)
                    return

        threading.Thread(target=stop_on_cancel, daemon=True).start()
        try:
            for line in proc.stdout:
                if cancel.is_set():
                    raise Cancelled()
                if not line.startswith(PROGRESS):
                    continue
                parts = line.split()
                try:
                    done = float(parts[1])
                    total = next((float(x) for x in parts[2:4] if x not in ("NA", "None")), 0.0)
                except (ValueError, IndexError):
                    continue
                if total > 0:
                    progress(0.9 * min(1.0, done / total))
            proc.wait(timeout=60)
        except BaseException:
            stop_tree(proc)
            raise
        finally:
            reader.join(timeout=2)
        if cancel.is_set():
            raise Cancelled()
        if proc.returncode != 0:
            kind, message = classify_error("".join(errors))
            raise EngineError(kind, message)
