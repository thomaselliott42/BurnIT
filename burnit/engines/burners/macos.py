"""macOS: drutil (built in) to burn; audio CDs mount as AIFF files, which is how they're read.

drutil works with Apple's own drives and almost every USB CD/DVD writer.
"""

from __future__ import annotations

import plistlib
import re
import shutil
import struct
import threading
import time
from pathlib import Path

from .. import BurnItem, DiscTrack, Drive, EngineError
from . import SPEEDS, last_error, run, stream

DRUTIL = "/usr/bin/drutil"


def drutil() -> str:
    return shutil.which("drutil") or DRUTIL


def parse_list(text: str) -> list[tuple[str, str]]:
    """`drutil list` -> [(index, "Vendor Product")], using the header's column positions."""
    lines = text.splitlines()
    header = next((ln for ln in lines if "Vendor" in ln and "Product" in ln), "")
    vend = header.find("Vendor")
    rev = header.find("Rev")
    drives = []
    for ln in lines:
        m = re.match(r"^\s*(\d+)\s", ln)
        if not m:
            continue
        if vend >= 0 and rev > vend:
            name = ln[vend:rev]
        else:
            name = ln[m.end():]
        drives.append((m.group(1), " ".join(name.split()) or "CD/DVD drive"))
    return drives


def parse_status(text: str) -> dict:
    """`drutil status` -> {"media": blank|used|none|wrong, "rewritable": bool, "device": "/dev/disk4", "type": "CD-R",
    "seconds": how much audio the free space holds (blocks, 75 to a second), or None}"""
    low = text.lower()
    info = {"media": "none", "rewritable": False, "device": "", "type": "", "seconds": None}
    if "no media" in low or "media is busy" in low:
        return info
    m = re.search(r"Type:\s*(\S+)", text)
    info["type"] = m.group(1) if m else ""
    m = re.search(r"Name:\s*(/dev/\S+)", text)
    info["device"] = m.group(1) if m else ""
    m = re.search(r"Writability:\s*(.*)", text)
    writability = m.group(1).lower() if m else ""
    if not info["type"]:
        return info
    if not info["type"].upper().startswith("CD"):
        info["media"] = "wrong"  # a DVD or Blu-ray: can't be an audio CD
        return info
    m = re.search(r"Space Free:.*?blocks:\s*(\d+)", text)
    info["seconds"] = int(m.group(1)) / 75 if m and int(m.group(1)) > 0 else None
    info["rewritable"] = "erasable" in writability or info["type"].upper() == "CD-RW"
    info["media"] = "blank" if "blank" in writability else "used"
    return info


def aiff_duration(path: Path) -> float:
    """Length of an AIFF file from its COMM chunk (the files macOS shows for an audio CD)."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"FORM" or head[8:12] not in (b"AIFF", b"AIFC"):
                return 0.0
            while True:
                chunk = f.read(8)
                if len(chunk) < 8:
                    return 0.0
                cid, size = chunk[:4], struct.unpack(">I", chunk[4:])[0]
                if cid == b"COMM":
                    data = f.read(18)
                    frames = struct.unpack(">I", data[2:6])[0]
                    rate = extended(data[8:18])
                    return frames / rate if rate else 0.0
                f.seek(size + (size & 1), 1)
    except OSError:
        return 0.0


def extended(b: bytes) -> float:
    """80-bit IEEE 754 extended float (AIFF's sample rate) -> float."""
    exponent = struct.unpack(">H", b[:2])[0]
    mantissa = struct.unpack(">Q", b[2:10])[0]
    sign = -1 if exponent & 0x8000 else 1
    exponent &= 0x7FFF
    if exponent == 0 and mantissa == 0:
        return 0.0
    return sign * mantissa * 2.0 ** (exponent - 16383 - 63)


def track_files(folder: Path) -> list[tuple[int, Path, str]]:
    """'1 Audio Track.aiff', '2 Song Name.aiff'... -> [(1, path, ''), (2, path, 'Song Name')]"""
    found = []
    for p in folder.glob("*.aif*"):
        m = re.match(r"^(\d+)\s*(.*?)\.aiff?$", p.name, re.I)
        if not m:
            continue
        title = m.group(2).strip()
        if re.fullmatch(r"(audio )?track( \d+)?", title, re.I):
            title = ""
        found.append((int(m.group(1)), p, title))
    return sorted(found)


class MacBurner:
    audio_format = "aiff"
    verifies_itself = True  # drutil reads the disc back as part of burning, unless told -noverify

    def available(self) -> tuple[bool, str]:
        return (True, "") if Path(drutil()).exists() else (False, "drutil is missing from this Mac.")

    def drives(self) -> list[Drive]:
        try:
            listing = run([drutil(), "list"]).stdout
        except Exception:
            return []
        found = []
        for index, name in parse_list(listing):
            try:
                status = parse_status(run([drutil(), "-drive", index, "status"]).stdout)
            except Exception:
                status = {"media": "none", "rewritable": False}
            found.append(Drive(id=index, name=name, media=status["media"], rewritable=status["rewritable"],
                               capacity=status.get("seconds") if status["media"] == "blank" else None))
        return found

    def status(self, drive_id: str) -> dict:
        return parse_status(run([drutil(), "-drive", drive_id, "status"]).stdout)

    def close_tray(self, drive_id: str) -> None:
        run([drutil(), "-drive", drive_id, "tray", "close"])
        time.sleep(4)  # let the Mac spin up and read the disc

    def eject(self, drive_id: str) -> None:
        run([drutil(), "-drive", drive_id, "tray", "eject"])

    def erase(self, drive_id: str, progress, cancel: threading.Event, log=None) -> None:
        code, output = stream([drutil(), "-drive", drive_id, "erase", "quick"], lambda line: None, cancel, log=log)
        if code != 0:
            raise EngineError("burn", f"Wiping the disc failed: {last_error(output)}")
        progress(1.0)

    def cd_text(self) -> tuple[bool, str]:
        return False, "The Mac’s burning tool (drutil) can’t write song names onto a disc."

    def burn(self, drive_id: str, items: list[BurnItem], mode: str, speed: str, verify: bool,
             eject: bool, label: str, progress, cancel: threading.Event, log=None, cd_text: bool = False) -> None:
        # The converted files, named so they sort in order; or a disc image, which drutil burns as it is.
        source = Path(items[0].path) if mode == "iso" else Path(items[0].path).parent
        args = [drutil(), "-drive", drive_id, "burn"]
        if mode == "mp3":
            args += ["-nohfsplus", "-noudf"]  # plain ISO 9660 + Joliet, what car stereos read
        elif mode == "audio":
            args.append("-audio")
        if SPEEDS.get(speed):
            args += ["-speed", str(SPEEDS[speed])]
        if not verify:
            args.append("-noverify")
        if not eject:
            args.append("-mount")  # keep the disc in (and open it) rather than pushing it out
        args.append(str(source))

        stage = {"name": ""}

        def on_line(line: str) -> None:
            low = line.lower()
            for word in ("preparing", "writing", "closing", "verifying", "finishing"):
                if word in low:
                    stage["name"] = word
            m = re.findall(r"(\d{1,3}(?:\.\d+)?)\s*%", line)
            if m and stage["name"] in ("", "writing"):
                progress(min(1.0, float(m[-1]) / 100))
            elif stage["name"] in ("closing", "verifying", "finishing"):
                progress(1.0)

        code, output = stream(args, on_line, cancel, log=log)
        if code != 0 or "burn failed" in output.lower():
            if stage["name"] == "verifying":  # it burned all the way, then didn't read back
                raise EngineError("verify", f"drutil couldn’t read it back: {last_error(output)}")
            raise EngineError("burn", f"The drive stopped: {last_error(output)}")


class MacReader:
    def available(self) -> tuple[bool, str]:
        return (True, "") if Path(drutil()).exists() else (False, "drutil is missing from this Mac.")

    def _mount_point(self, drive_id: str) -> Path:
        status = parse_status(run([drutil(), "-drive", drive_id, "status"]).stdout)
        if status["media"] == "none":
            raise EngineError("disc", "There’s no disc in the drive.")
        if status["media"] == "blank":
            raise EngineError("disc", "That disc is blank, so there’s nothing on it to edit.")
        device = status["device"]
        for _ in range(10):  # macOS can take a few seconds to show a new CD
            if device:
                try:
                    info = plistlib.loads(run(["diskutil", "info", "-plist", device]).stdout.encode("utf-8"))
                except Exception:
                    info = {}
                mount = info.get("MountPoint") or ""
                if mount and Path(mount).is_dir():
                    return Path(mount)
            time.sleep(1)
            device = device or parse_status(run([drutil(), "-drive", drive_id, "status"]).stdout)["device"]
        raise EngineError("disc", "The CD hasn’t shown up in Finder yet. Wait a few seconds and try again.")

    def read(self, drive_id: str) -> list[DiscTrack]:
        folder = self._mount_point(drive_id)
        files = track_files(folder)
        if not files:
            raise EngineError("disc", "There’s no music on this disc that BurnIT can read.")
        return [DiscTrack(number=n, duration=aiff_duration(p), title=title or f"Track {n}", source=str(p))
                for n, p, title in files]

    def extract(self, drive_id: str, track: DiscTrack, workdir: Path, progress, cancel) -> Path:
        path = Path(track.source)
        if not path.is_file():
            raise EngineError("disc", "The CD came out before it was copied. Put it back and retry.")
        return path  # ffmpeg reads straight from the disc

    def check(self, drive_id: str, expected, files, mode: str, cancel, log=None) -> None:
        # Never needed: MacBurner.verifies_itself, as drutil checks the disc while burning.
        raise EngineError("unchecked", "On a Mac, drutil checks the disc while it burns.")
