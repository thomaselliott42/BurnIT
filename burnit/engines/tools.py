"""The free tools BurnIT relies on, and keeping them up to date.

  yt-dlp  downloads the audio. YouTube changes often, so it's fetched on first run into the
          user's data folder and updated from there, never bundled.
  Deno    the JavaScript runtime yt-dlp now needs to solve YouTube's checks. Also fetched.
  ffmpeg  converts audio. Bundled with the app (imageio-ffmpeg), so always there.
  burner  the system's own disc-burning support: IMAPI2 on Windows, drutil on macOS,
          wodim or cdrecord on Linux (the one thing Linux users may need to install).

Downloads come from the projects' official GitHub releases and are checked against the
SHA-256 sums published alongside them.
"""

from __future__ import annotations

import hashlib
import http.client
import logging
import platform
import re
import shutil
import ssl
import stat
import subprocess
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from .. import __version__
from ..audio import Ffmpeg
from ..procs import run_tool
from ..storage import replace
from . import EngineError

log = logging.getLogger(__name__)

YTDLP_RELEASES = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/"
DENO_RELEASES = "https://github.com/denoland/deno/releases/latest/download/"
DENO_MIN = (2, 3, 0)


def machine() -> str:
    m = platform.machine().lower()
    if m in ("amd64", "x86_64", "x64"):
        return "x86_64"
    if m in ("arm64", "aarch64", "armv8l"):
        return "arm64"
    return m


def ytdlp_asset() -> str | None:
    arch = machine()
    if sys.platform == "win32":
        return "yt-dlp_arm64.exe" if arch == "arm64" else "yt-dlp.exe"
    if sys.platform == "darwin":
        return "yt-dlp_macos"  # universal: Intel and Apple silicon
    if sys.platform.startswith("linux"):
        return {"x86_64": "yt-dlp_linux", "arm64": "yt-dlp_linux_aarch64"}.get(arch)
    return None


def deno_asset() -> str | None:
    arch = machine()
    target = {
        ("win32", "x86_64"): "x86_64-pc-windows-msvc",
        ("win32", "arm64"): "x86_64-pc-windows-msvc",  # runs under Windows' x64 emulation
        ("darwin", "x86_64"): "x86_64-apple-darwin",
        ("darwin", "arm64"): "aarch64-apple-darwin",
        ("linux", "x86_64"): "x86_64-unknown-linux-gnu",
        ("linux", "arm64"): "aarch64-unknown-linux-gnu",
    }.get(("linux" if sys.platform.startswith("linux") else sys.platform, arch))
    return f"deno-{target}.zip" if target else None


def ssl_context() -> ssl.SSLContext:
    """Trust the system's certificates (which may include a company proxy's) and certifi's as well.

    A frozen app on macOS often can't see the system's certificates, which is what certifi covers.
    """
    ctx = ssl.create_default_context()
    try:
        import certifi

        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    return ctx


def fetch(url: str, dest: Path, progress: Callable[[float], None] | None = None, timeout: float = 60) -> None:
    """Download url to dest, via a temporary file so a broken download never looks finished."""
    req = urllib.request.Request(url, headers={"User-Agent": f"BurnIT/{__version__}"})
    tmp = dest.with_name(dest.name + ".download")
    try:
        with urllib.request.urlopen(req, context=ssl_context(), timeout=timeout) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(min(1.0, done / total))
            if total and done < total:  # the connection closed early, without saying so
                raise EngineError("network", f"The download of {dest.name} was cut short. Try again.")
        replace(tmp, dest)
    except (OSError, http.client.HTTPException, ValueError, EngineError) as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        if isinstance(e, EngineError):
            raise
        raise EngineError("network", f"Couldn't download {dest.name}: {getattr(e, 'reason', e)}") from e


def fetch_text(url: str, timeout: float = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": f"BurnIT/{__version__}"})
    try:
        with urllib.request.urlopen(req, context=ssl_context(), timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise EngineError("network", f"Couldn't reach {url.split('/')[2]}: {getattr(e, 'reason', e)}") from e


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def expected_sum(sums: str, name: str) -> str | None:
    """Find a file's hash in a SHA256SUMS-style listing ("<hash>  <name>", any case)."""
    for line in sums.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == name and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    # PowerShell's listing, as Deno publishes for Windows: "Algorithm : SHA256 / Hash : <hash> / Path : ..."
    m = re.search(r"^\s*Hash\s*:\s*([0-9a-fA-F]{64})\s*$", sums, re.M)
    if m:
        return m.group(1).lower()
    # Otherwise a .sha256sum file holding just the one hash.
    found = set(h.lower() for h in re.findall(r"\b[0-9a-fA-F]{64}\b", sums))
    return found.pop() if len(found) == 1 and len(sums.split()) <= 3 else None


def run_version(cmd: list[str]) -> str:
    """First line of a tool's --version output, or "" if it won't run."""
    try:
        out = run_tool(cmd, timeout=60)  # stops all of it: yt-dlp is a launcher and the real program
    except (OSError, subprocess.SubprocessError):
        return ""
    text = (out.stdout or out.stderr or "").strip()
    return text.splitlines()[0].strip() if out.returncode == 0 and text else ""


def version_tuple(text: str) -> tuple[int, ...]:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else ()


class ToolManager:
    def __init__(self, folder: Path, burner=None, reader=None, ffmpeg: Ffmpeg | None = None):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._burner = burner
        self._reader = reader
        self._ffmpeg = ffmpeg or Ffmpeg()
        self._lock = threading.Lock()
        self._busy: dict[str, tuple[str, float]] = {}  # tool id -> (status, progress) while working
        self._errors: dict[str, str] = {}
        self._versions: dict[str, tuple[float, str]] = {}

    # ------------------------------------------------------------------ where things are

    @property
    def ytdlp(self) -> Path:
        return self.folder / ("yt-dlp.exe" if sys.platform == "win32" else "yt-dlp")

    @property
    def deno(self) -> Path:
        return self.folder / ("deno.exe" if sys.platform == "win32" else "deno")

    @property
    def cache_dir(self) -> Path:
        return self.folder / "cache"

    def ready(self) -> bool:
        return self.ytdlp.is_file() and self.deno.is_file() and self._ffmpeg.available

    # ------------------------------------------------------------------ status for the screen

    def status(self) -> list[dict]:
        items = [
            self._item("yt-dlp", "yt-dlp", "Downloads the audio from YouTube links", self.ytdlp,
                       lambda: run_version([str(self.ytdlp), "--version"])),
            self._item("deno", "Deno", "Solves YouTube’s JavaScript checks for yt-dlp", self.deno,
                       lambda: run_version([str(self.deno), "--version"]).replace("deno ", "").split(" ")[0]),
            self._item("ffmpeg", "ffmpeg", "Turns downloads into CD-quality audio (built in)",
                       Path(self._ffmpeg.exe) if self._ffmpeg.exe else None, lambda: "built in"),
        ]
        if self._burner is not None:
            ok, note = self._burner.available()
            items.append({"id": "burner", "name": "Disc burning", "purpose": burner_purpose(),
                          "status": "ready" if ok else "missing", "progress": 1.0 if ok else 0.0,
                          "version": "", "note": "" if ok else note})
        if self._reader is not None:
            ok, note = self._reader.available()
            items.append({"id": "reader", "name": "Reading discs", "purpose": "Copies music off a CD so you can edit it",
                          "status": "ready" if ok else "missing", "progress": 1.0 if ok else 0.0,
                          "version": "", "note": "" if ok else note, "optional": True})
        return items

    def _item(self, tid: str, name: str, purpose: str, path: Path | None, version) -> dict:
        present = path is not None and path.is_file()
        with self._lock:
            busy = self._busy.get(tid)
            error = self._errors.get(tid, "")
        if busy:
            status, progress = busy
        elif error:
            status, progress = "error", 0.0
        else:
            status, progress = ("ready", 1.0) if present else ("waiting", 0.0)
        return {"id": tid, "name": name, "purpose": purpose, "status": status, "progress": progress,
                "version": self._version(tid, path, version) if present and not busy else "", "note": error}

    def _version(self, tid: str, path: Path, read) -> str:
        """Asking a tool its version starts a process, so remember it until the file changes."""
        try:
            stamp = path.stat().st_mtime
        except OSError:
            return ""
        with self._lock:
            cached = self._versions.get(tid)
        if cached and cached[0] == stamp:
            return cached[1]
        value = read()
        with self._lock:
            self._versions[tid] = (stamp, value)
        return value

    def _set(self, tid: str, status: str | None, progress: float = 0.0) -> None:
        with self._lock:
            if status is None:
                self._busy.pop(tid, None)
            else:
                self._busy[tid] = (status, progress)

    # ------------------------------------------------------------------ install and update

    def install(self, progress: Callable[[list[dict]], None]) -> None:
        """Fetch whatever is missing. Raises EngineError if something couldn't be fetched."""
        failures = []
        for tid, present, get in (("yt-dlp", self.ytdlp.is_file(), self._get_ytdlp),
                                  ("deno", self.deno.is_file(), self._get_deno)):
            if present:
                continue
            try:
                get(progress, "downloading")
                with self._lock:
                    self._errors.pop(tid, None)
            except Exception as e:  # never a setup screen left waiting: anything unforeseen shows as a failure
                if not isinstance(e, EngineError):
                    log.exception("setting up %s failed", tid)
                message = e.message if isinstance(e, EngineError) else f"Couldn’t set up {tid} ({e}). Try again."
                with self._lock:
                    self._errors[tid] = message
                failures.append(message)
            finally:
                self._set(tid, None)
                progress(self.status())
        if failures:
            raise EngineError("setup", failures[0])

    def update(self, progress: Callable[[list[dict]], None]) -> bool:
        """Bring yt-dlp up to date and make sure Deno is new enough. True if anything changed."""
        if not self.ytdlp.is_file() or not self.deno.is_file():
            self.install(progress)
            return True
        changed = False
        before = run_version([str(self.ytdlp), "--version"])
        self._set("yt-dlp", "updating", 0.3)
        progress(self.status())
        try:
            out = run_tool([str(self.ytdlp), "-U"], timeout=300)
            if out.returncode != 0:  # self-update can be refused (e.g. permissions): fetch it fresh
                self._get_ytdlp(progress, "updating")
        except (OSError, subprocess.SubprocessError):
            self._get_ytdlp(progress, "updating")
        finally:
            self._set("yt-dlp", None)
        changed |= run_version([str(self.ytdlp), "--version"]) != before
        if version_tuple(run_version([str(self.deno), "--version"])) < DENO_MIN:
            try:
                self._get_deno(progress, "updating")
                changed = True
            finally:
                self._set("deno", None)
        with self._lock:
            self._errors.clear()
        progress(self.status())
        return changed

    def _get_ytdlp(self, progress, status: str) -> None:
        asset = ytdlp_asset()
        if not asset:
            raise EngineError("setup", "yt-dlp has no build for this kind of computer.")
        self._set("yt-dlp", status, 0.0)
        progress(self.status())
        sums = fetch_text(YTDLP_RELEASES + "SHA2-256SUMS")
        want = expected_sum(sums, asset)
        tmp = self.folder / (asset + ".new")

        def tick(fraction: float) -> None:
            self._set("yt-dlp", status, fraction)
            progress(self.status())

        fetch(YTDLP_RELEASES + asset, tmp, tick, timeout=120)
        if not want or sha256(tmp) != want:
            tmp.unlink(missing_ok=True)
            raise EngineError("setup", "The yt-dlp download didn't match its published checksum, so it wasn't used.")
        make_executable(tmp)
        replace(tmp, self.ytdlp)

    def _get_deno(self, progress, status: str) -> None:
        asset = deno_asset()
        if not asset:
            raise EngineError("setup", "Deno has no build for this kind of computer.")
        self._set("deno", status, 0.0)
        progress(self.status())
        want = expected_sum(fetch_text(DENO_RELEASES + asset + ".sha256sum"), asset)
        archive = self.folder / asset

        def tick(fraction: float) -> None:
            self._set("deno", status, fraction * 0.95)
            progress(self.status())

        fetch(DENO_RELEASES + asset, archive, tick, timeout=180)
        try:
            if not want or sha256(archive) != want:
                raise EngineError("setup", "The Deno download didn't match its published checksum, so it wasn't used.")
            name = "deno.exe" if sys.platform == "win32" else "deno"
            with zipfile.ZipFile(archive) as z:
                member = next((m for m in z.namelist() if m.rsplit("/", 1)[-1] == name), None)
                if member is None:
                    raise EngineError("setup", "The Deno download didn't contain Deno.")
                tmp = self.folder / (name + ".new")
                with z.open(member) as src, open(tmp, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            make_executable(tmp)
            replace(tmp, self.deno)
        except zipfile.BadZipFile as e:
            raise EngineError("setup", "The Deno download was damaged. Try again.") from e
        finally:
            archive.unlink(missing_ok=True)


def make_executable(path: Path) -> None:
    if sys.platform != "win32":
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def burner_purpose() -> str:
    if sys.platform == "win32":
        return "Windows’ own CD burning (IMAPI2)"
    if sys.platform == "darwin":
        return "macOS’s own CD burning (drutil)"
    return "Writes the CD (wodim or cdrecord)"
