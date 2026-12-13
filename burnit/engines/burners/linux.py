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
import tempfile
import threading
import time
import wave
from pathlib import Path

from ... import cdtext
from .. import BurnItem, Cancelled, DiscTrack, Drive, EngineError
from . import (CHECK_SECONDS, SPEEDS, SPOT, clock, compare_files, compare_tracks, last_error, overall, run, spots, stream,
               where)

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


def parse_isoinfo(text: str) -> dict[str, int]:
    """The files at the top of a disc, {name: size}, from `isoinfo -J -l`."""
    found: dict[str, int] = {}
    root = False
    for line in text.splitlines():
        if line.startswith("Directory listing of "):
            root = line.strip() == "Directory listing of /"
            continue
        m = re.match(r"^(-)\S{9}\s+\d+\s+\d+\s+\d+\s+(\d+)\s+\w{3}\s+\d{1,2}\s+\d{4}\s+\[\s*\d+\s+\d+\]\s+(.*?)\s*$", line)
        if root and m:
            found[re.sub(r";1$", "", m.group(3))] = int(m.group(2))
    return found


def parse_atip(text: str) -> dict:
    """The parts of `wodim -atip` BurnIT uses: whether the disc can be wiped, who made it, and
    how much it holds (where its lead-out starts, in sectors: 75 to a second)."""
    info: dict = {"erasable": bool(re.search(r"^\s*Is erasable", text, re.M | re.I))}
    m = re.search(r"ATIP start of lead out:\s*(\d+)", text)
    if m and int(m.group(1)) > 0:
        info["seconds"] = int(m.group(1)) / 75
    m = re.search(r"^\s*Manufacturer:\s*(.+?)\s*$", text, re.M)
    if m and m.group(1).lower() not in ("unknown", "unknown manufacturer"):
        info["maker"] = m.group(1)[:60]
    return info


def cd_time(seconds: float) -> str:
    """cdparanoia's time within a track: minutes:seconds.sectors (75 to a second)."""
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02d}.{min(74, int((seconds - whole) * 75)):02d}"


def parse_toc(text: str) -> list[DiscTrack]:
    """cdparanoia -Q's table: '  1.    16503 [03:40.03]        0 [00:00.00]    no   no  2'"""
    tracks = []
    for m in re.finditer(r"^\s*(\d+)\.\s+(\d+)\s+\[[\d:.]+\]\s+(\d+)\s+\[", text, re.M):
        tracks.append(DiscTrack(number=int(m.group(1)), duration=int(m.group(2)) / 75.0))
    return tracks


class LinuxBurner:
    audio_format = "wav"
    verifies_itself = False

    def available(self) -> tuple[bool, str]:
        if burn_tool():
            return True, ""
        return False, "Install wodim to burn CDs (sudo apt install wodim), then restart BurnIT."

    def __init__(self):
        self._atip: dict[str, tuple[str, dict]] = {}  # device -> (its media then, what -atip said)

    def cd_text(self) -> tuple[bool, str]:
        tool = burn_tool()
        if not tool:
            return False, self.available()[1]
        if "cdrskin" in Path(os.path.realpath(tool)).name:  # Fedora's cdrecord can be cdrskin underneath
            return False, "cdrskin, the burning tool here, can’t write song names from BurnIT. Install wodim to have them."
        return True, ""

    def drives(self) -> list[Drive]:
        found = []
        for dev in device_paths():
            if not can_write(dev):
                continue
            media = media_state(dev)
            info = self._disc_info(dev, media)
            found.append(Drive(id=dev, name=f"{drive_name(dev)} ({Path(dev).name})", media=media,
                               rewritable=media == "used" and info.get("erasable", False),
                               maker=info.get("maker", "") if media == "blank" else "",
                               capacity=info.get("seconds") if media == "blank" else None))
        return found

    def _disc_info(self, dev: str, media: str) -> dict:
        """What `wodim -atip` says about the disc in dev. It spins the disc up, so it's asked once
        a disc goes in, not every time the drives are looked at."""
        if media not in ("blank", "used"):
            self._atip.pop(dev, None)
            return {}
        cached = self._atip.get(dev)
        if cached and cached[0] == media:
            return cached[1]
        info: dict = {}
        tool = burn_tool()
        if tool:
            try:
                out = run([tool, f"dev={dev}", "-atip"], timeout=20)
                info = parse_atip(out.stdout + out.stderr)
            except Exception:
                info = {}
        self._atip[dev] = (media, info)
        return info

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
             eject: bool, label: str, progress, cancel: threading.Event, log=None, cd_text: bool = False) -> None:
        tool = burn_tool()
        if not tool:
            raise EngineError("burn", self.available()[1])
        args = [tool, "-v", f"dev={drive_id}"]
        if SPEEDS.get(speed):
            args.append(f"speed={SPEEDS[speed]}")
        if eject:
            args.append("-eject")

        if mode in ("mp3", "iso"):
            iso = Path(items[0].path) if mode == "iso" else self._make_iso(items, label, cancel, log, drive_id)
            args += ["-data", str(iso)]
            durations = [1.0]
        else:
            if cd_text and self.cd_text()[0]:
                # CD-Text goes in the lead-in, which wodim only writes disc-at-once. Each track
                # keeps its 2-second gap: no .inf says otherwise (no Index0 line).
                write_infs(items, label)
                args += ["-dao", "-useinfo", "-text"]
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

    def _make_iso(self, items: list[BurnItem], label: str, cancel, log=None, drive_id: str = "") -> Path:
        tool = iso_tool()
        if not tool:
            raise EngineError("burn", "MP3 CDs need genisoimage on Linux (sudo apt install genisoimage).")
        folder = Path(items[0].path).parent
        # One image for each burner: burning on two at once, each makes its own.
        iso = folder.parent / f"disc-{re.sub(r'[^A-Za-z0-9]+', '', drive_id) or 'cd'}.iso"
        volume = re.sub(r"[^A-Za-z0-9_ ]", "", label)[:32].strip() or "BURNIT"
        code, output = stream([*tool, "-J", "-r", "-input-charset", "utf-8", "-V", volume, "-o", str(iso), str(folder)],
                              lambda line: None, cancel, log=log)
        if code != 0:
            raise EngineError("burn", f"Making the disc image failed: {last_error(output)}")
        return iso


def write_infs(items: list[BurnItem], label: str) -> None:
    """An .inf beside each track's WAV, with the names for wodim -useinfo -text to write as CD-Text."""
    performer = cdtext.disc_performer([i.artist for i in items])
    title, artist, names = cdtext.fit(label, performer, [(i.title, i.artist) for i in items])
    for number, (item, (name, by)) in enumerate(zip(items, names), 1):
        path = Path(item.path)
        try:
            with wave.open(str(path), "rb") as w:
                data = w.getnframes() * w.getnchannels() * w.getsampwidth()
        except (OSError, EOFError, wave.Error) as e:
            raise EngineError("burn", f"Couldn’t read track {number}’s audio to write its name: {e}") from e
        inf = path.with_suffix(".inf")
        part = inf.with_name(f"{inf.name}.{os.getpid()}-{threading.get_ident()}")  # two burners at once each write it
        part.write_bytes(cdtext.inf_file(title, artist, name, by, number, data))
        os.replace(part, inf)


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

    def check(self, drive_id: str, expected: list[float], files: list[tuple[str, int]], mode: str,
              cancel: threading.Event, log=None) -> None:
        log = log or (lambda line: None)
        if mode == "mp3":
            problem = compare_files(self._files_on(drive_id, cancel, log), files)
            if problem:
                raise EngineError("verify", problem)
            return
        if not shutil.which("cdparanoia"):
            raise EngineError("unchecked", "Install cdparanoia to check discs after burning (sudo apt install cdparanoia).")
        tracks: list[DiscTrack] = []
        for _ in range(8):  # the drive can take a few seconds to settle after burning
            out = run(["cdparanoia", "-Q", "-d", drive_id], timeout=60)
            tracks = parse_toc(out.stderr + out.stdout)
            if tracks:
                break
            if cancel.wait(2.5):
                raise Cancelled()
        log("Read back: " + (", ".join(f"track {t.number} {clock(t.duration)}" for t in tracks) or "no tracks"))
        problem = compare_tracks(tracks, expected)
        if problem:
            raise EngineError("verify", problem)
        # A quick read test: a couple of seconds at the start, middle and end of each track.
        deadline = time.monotonic() + CHECK_SECONDS
        with tempfile.TemporaryDirectory(prefix="burnit-check-") as folder:
            out_file = Path(folder) / "spot.wav"
            for t in tracks:
                for at in spots(t.duration):
                    if time.monotonic() > deadline:
                        log(f"Out of time for the read test: stopped at track {t.number}.")
                        return
                    end = min(at + SPOT, max(at + 0.2, t.duration - 0.1))
                    span = f"{t.number}[{cd_time(at)}]-{t.number}[{cd_time(end)}]"
                    out_file.unlink(missing_ok=True)
                    code, output = stream(["cdparanoia", "-q", "-Z", "-d", drive_id, span, str(out_file)],
                                          lambda line: None, cancel, log=log)
                    if code != 0 or not out_file.is_file() or out_file.stat().st_size < 44 + 75 * 2352 * 0.2:
                        raise EngineError("verify", f"Track {t.number} wouldn’t read back {where(at, t.duration)}.")

    def _files_on(self, drive_id: str, cancel: threading.Event, log) -> dict[str, int]:
        """The files on an MP3 disc: from where it's mounted, if it is, or else with isoinfo."""
        try:
            mounts = Path("/proc/mounts").read_text().splitlines()
        except OSError:
            mounts = []
        for line in mounts:
            parts = line.split()
            if len(parts) > 1 and parts[0] == drive_id:
                folder = Path(parts[1].replace("\\040", " "))
                found = {p.name: p.stat().st_size for p in folder.iterdir() if p.is_file()}
                log(f"Read back from {folder}: {len(found)} files")
                return found
        tool = shutil.which("isoinfo")
        if not tool:
            raise EngineError("unchecked", "Install genisoimage to check MP3 discs after burning (it has isoinfo).")
        found = {}
        for _ in range(8):  # the drive can take a few seconds to settle after burning
            out = run([tool, "-J", "-l", "-i", drive_id], timeout=60)
            found = parse_isoinfo(out.stdout)
            if found:
                break
            if cancel.wait(2.5):
                raise Cancelled()
        log(f"Read back with isoinfo: {len(found)} files")
        return found
