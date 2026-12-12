"""Linux: wodim or cdrecord to burn, cdparanoia to read, the kernel's CD-ROM interface for status.

On Debian/Ubuntu: sudo apt install wodim cdparanoia genisoimage
On Fedora:        sudo dnf install cdrskin cdparanoia genisoimage   (cdrskin answers to cdrecord)
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import threading
import time
from pathlib import Path

from .. import BurnItem, Cancelled, DiscTrack, Drive, EngineError
from . import SPEEDS, last_error, overall, run, stream

try:
    import fcntl  # Linux only. Without it this file still imports, so its parsers can be tested anywhere.
except ImportError:
    fcntl = None

CDROM_DRIVE_STATUS = 0x5326
CDROMREADTOCHDR = 0x5305
CDROMEJECT = 0x5309
CDROMCLOSETRAY = 0x5319
CDROM_GET_CAPABILITY = 0x5331
CDSL_CURRENT = 0x7FFFFFFF
CDS_NO_DISC, CDS_TRAY_OPEN, CDS_DRIVE_NOT_READY, CDS_DISC_OK = 1, 2, 3, 4
CDC_CD_R, CDC_CD_RW = 0x2000, 0x4000

PROGRESS = re.compile(r"Track\s+(\d+):\s+(\d+)\s+of\s+(\d+)\s+MB written")


def burn_tool() -> str | None:
    return shutil.which("wodim") or shutil.which("cdrecord") or shutil.which("cdrskin")


def iso_tool() -> list[str] | None:
    for name in ("genisoimage", "mkisofs"):
        path = shutil.which(name)
        if path:
            return [path]
    xorriso = shutil.which("xorriso")
    return [xorriso, "-as", "mkisofs"] if xorriso else None


def device_paths() -> list[str]:
    return sorted(str(p) for p in Path("/dev").glob("sr[0-9]*"))


def drive_name(dev: str) -> str:
    base = Path("/sys/block") / Path(dev).name / "device"
    parts = []
    for f in ("vendor", "model"):
        try:
            parts.append((base / f).read_text().strip())
        except OSError:
            pass
    return " ".join(p for p in parts if p) or "CD drive"


def can_write(dev: str) -> bool:
    try:
        fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        caps = fcntl.ioctl(fd, CDROM_GET_CAPABILITY, 0)
        return bool(caps & (CDC_CD_R | CDC_CD_RW))
    except OSError:
        return False
    finally:
        os.close(fd)


def media_state(dev: str) -> str:
    """blank | used | none, from the kernel: is there a disc, and does it have a table of contents?"""
    try:
        fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return "none"
    try:
        status = fcntl.ioctl(fd, CDROM_DRIVE_STATUS, CDSL_CURRENT)
        if status != CDS_DISC_OK:
            return "none"
        if not_a_cd(udev_media(dev)):
            return "wrong"  # a DVD or Blu-ray: the kernel's CD interface reads those too
        try:
            fcntl.ioctl(fd, CDROMREADTOCHDR, struct.pack("BB", 0, 0))
            return "used"
        except OSError:
            return "blank"  # a disc with no table of contents is an empty one
    except OSError:
        return "none"
    finally:
        os.close(fd)


def udev_media(dev: str) -> dict[str, str]:
    """What udev's cdrom_id found out about the disc in a drive (ID_CDROM_MEDIA_* properties)."""
    tool = shutil.which("udevadm")
    if not tool:
        return {}
    try:
        out = subprocess.run([tool, "info", "--query=property", f"--name={dev}"], capture_output=True, text=True,
                             timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def not_a_cd(props: dict[str, str]) -> bool:
    return any(k.startswith(("ID_CDROM_MEDIA_DVD", "ID_CDROM_MEDIA_BD", "ID_CDROM_MEDIA_HDDVD")) and v == "1"
               for k, v in props.items())


def tray(dev: str, close: bool) -> None:
    try:
        fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return
    try:
        fcntl.ioctl(fd, CDROMCLOSETRAY if close else CDROMEJECT, 0)
    except OSError:
        pass
    finally:
        os.close(fd)
    if close:
        time.sleep(4)  # give the drive a moment to spin up and read the disc


def parse_progress(line: str) -> tuple[int, float] | None:
    """'Track 03:   12 of   41 MB written ...' -> (3, 0.29)"""
    m = PROGRESS.search(line)
    if not m:
        return None
    number, done, total = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return number, (done / total if total else 0.0)


def parse_toc(text: str) -> list[DiscTrack]:
    """cdparanoia -Q's table: '  1.    16503 [03:40.03]        0 [00:00.00]    no   no  2'"""
    tracks = []
    for m in re.finditer(r"^\s*(\d+)\.\s+(\d+)\s+\[[\d:.]+\]\s+(\d+)\s+\[", text, re.M):
        tracks.append(DiscTrack(number=int(m.group(1)), duration=int(m.group(2)) / 75.0))
    return tracks


class LinuxBurner:
    audio_format = "wav"

    def available(self) -> tuple[bool, str]:
        if burn_tool():
            return True, ""
        return False, "Install wodim to burn CDs (sudo apt install wodim), then restart BurnIT."

    def drives(self) -> list[Drive]:
        found = []
        for dev in device_paths():
            if not can_write(dev):
                continue
            media = media_state(dev)
            rewritable = media == "used" and self._erasable(dev)
            found.append(Drive(id=dev, name=f"{drive_name(dev)} ({Path(dev).name})", media=media, rewritable=rewritable))
        return found

    def _erasable(self, dev: str) -> bool:
        tool = burn_tool()
        if not tool:
            return False
        try:
            out = run([tool, f"dev={dev}", "-atip"], timeout=20)
        except Exception:
            return False
        return "is erasable" in (out.stdout + out.stderr).lower()

    def close_tray(self, drive_id: str) -> None:
        tray(drive_id, close=True)

    def eject(self, drive_id: str) -> None:
        tray(drive_id, close=False)

    def erase(self, drive_id: str, progress, cancel: threading.Event, log=None) -> None:
        tool = burn_tool()
        if not tool:
            raise EngineError("burn", self.available()[1])
        code, output = stream([tool, "-v", f"dev={drive_id}", "blank=fast"], lambda line: None, cancel, log=log)
        if code != 0:
            raise EngineError("burn", f"Wiping the disc failed: {last_error(output)}")
        progress(1.0)

    def burn(self, drive_id: str, items: list[BurnItem], mode: str, speed: str, verify: bool,
             eject: bool, label: str, progress, cancel: threading.Event, log=None) -> None:
        tool = burn_tool()
        if not tool:
            raise EngineError("burn", self.available()[1])
        args = [tool, "-v", f"dev={drive_id}"]
        if SPEEDS.get(speed):
            args.append(f"speed={SPEEDS[speed]}")
        if eject:
            args.append("-eject")

        if mode == "mp3":
            iso = self._make_iso(items, label, cancel, log)
            args += ["-data", str(iso)]
            durations = [1.0]
        else:
            args += ["-pad", "-audio", *(str(i.path) for i in items)]
            durations = [i.duration for i in items]

        def on_line(line: str) -> None:
            parsed = parse_progress(line)
            if parsed:
                number, fraction = parsed
                progress(overall(durations, number - 1, fraction))
            elif line.lower().startswith("fixating"):
                progress(1.0)

        code, output = stream(args, on_line, cancel, log=log)
        if code != 0:
            raise EngineError("burn", f"The drive stopped: {last_error(output)}")

    def _make_iso(self, items: list[BurnItem], label: str, cancel, log=None) -> Path:
        tool = iso_tool()
        if not tool:
            raise EngineError("burn", "MP3 CDs need genisoimage on Linux (sudo apt install genisoimage).")
        folder = Path(items[0].path).parent
        iso = folder.parent / "disc.iso"
        volume = re.sub(r"[^A-Za-z0-9_ ]", "", label)[:32].strip() or "BURNIT"
        code, output = stream([*tool, "-J", "-r", "-input-charset", "utf-8", "-V", volume, "-o", str(iso), str(folder)],
                              lambda line: None, cancel, log=log)
        if code != 0:
            raise EngineError("burn", f"Making the disc image failed: {last_error(output)}")
        return iso


class LinuxReader:
    def available(self) -> tuple[bool, str]:
        if shutil.which("cdparanoia"):
            return True, ""
        return False, "Install cdparanoia to edit discs (sudo apt install cdparanoia)."

    def read(self, drive_id: str) -> list[DiscTrack]:
        if not shutil.which("cdparanoia"):
            raise EngineError("disc", self.available()[1])
        out = run(["cdparanoia", "-Q", "-d", drive_id], timeout=60)
        tracks = parse_toc(out.stderr + out.stdout)
        if not tracks:
            raise EngineError("disc", "There’s no music on this disc that BurnIT can read.")
        for t in tracks:
            t.title = f"Track {t.number}"
        return tracks

    def extract(self, drive_id: str, track: DiscTrack, workdir: Path, progress, cancel: threading.Event) -> Path:
        dest = workdir / f"track{track.number:02d}.wav"
        expected = track.duration * 75 * 2352 + 44
        done = threading.Event()

        def watch() -> None:  # cdparanoia's own progress display is hard to read, so watch the file grow
            while not done.wait(0.5):
                try:
                    progress(min(0.99, dest.stat().st_size / expected))
                except (OSError, Cancelled):
                    pass

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            code, output = stream(["cdparanoia", "-q", "-d", drive_id, "-w", str(track.number), str(dest)],
                                  lambda line: None, cancel)
        finally:
            done.set()
        if code != 0 or not dest.is_file():
            low = output.lower()
            if "no medium" in low or "unable to open disc" in low:
                raise EngineError("disc", "The CD came out before it was copied. Put it back and retry.")
            raise EngineError("disc", f"Couldn’t read track {track.number}: {last_error(output)}")
        return dest
