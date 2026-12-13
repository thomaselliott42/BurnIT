"""Windows: IMAPI2, the disc-burning service built into Windows, driven through COM (pywin32).

Audio CDs are written track-at-once (IDiscFormat2TrackAtOnce), which puts the standard
2-second gap between tracks. MP3 CDs are an ISO 9660 + Joliet file system image written
with IDiscFormat2Data. Reading a disc for editing talks to the drive directly
(IOCTL_CDROM_READ_TOC / IOCTL_CDROM_RAW_READ), the same way CD rippers do.
"""

from __future__ import annotations

import contextlib
import ctypes
import struct
import threading
import time
from pathlib import Path

from .. import BurnItem, Cancelled, DiscTrack, Drive, EngineError
from . import CHECK_SECONDS, SPEEDS, SPOT, clock, compare_files, compare_tracks, overall, spots, where

# IMAPI_MEDIA_PHYSICAL_TYPE
CDROM, CDR, CDRW = 1, 2, 3
FS_ISO9660, FS_JOLIET = 1, 2
SECTOR = 2352


def hresult(error) -> int:
    code = getattr(error, "hresult", None)
    if code is None and getattr(error, "args", None):
        code = error.args[0]
    try:
        return int(code) & 0xFFFFFFFF
    except (TypeError, ValueError):
        return 0


@contextlib.contextmanager
def com():
    """COM must be set up on every thread that uses it."""
    import pythoncom

    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


def dispatch(progid: str):
    import win32com.client

    return win32com.client.Dispatch(progid)


def recorders():
    """(drive letter, recorder object) for every drive IMAPI2 can write with."""
    master = dispatch("IMAPI2.MsftDiscMaster2")
    found = []
    for i in range(master.Count):
        rec = dispatch("IMAPI2.MsftDiscRecorder2")
        rec.InitializeDiscRecorder(master.Item(i))
        letters = [str(v).rstrip("\\") for v in (rec.VolumePathNames or ())]
        letter = letters[0] if letters else f"Drive {i + 1}"
        found.append((letter, rec))
    return found


def find_recorder(drive_id: str):
    for letter, rec in recorders():
        if letter.upper() == drive_id.upper():
            return rec
    raise EngineError("burn", f"The burner {drive_id} isn’t connected any more.")


def media_of(rec) -> tuple[str, bool, float | None]:
    """(blank | used | none | wrong, whether it's a CD-RW, how many seconds of audio a blank one holds)."""
    fmt = dispatch("IMAPI2.MsftDiscFormat2Data")
    try:
        if not fmt.IsRecorderSupported(rec):
            return "none", False, None
        fmt.Recorder = rec
        kind = fmt.CurrentPhysicalMediaType
    except Exception:  # no disc, a disc still spinning up, or one IMAPI2 can't use
        return "none", False, None
    if kind == CDROM:
        return "used", False, None  # a pressed CD from a shop: one to read with Edit a disc, never to burn
    if kind not in (CDR, CDRW):
        return ("wrong", False, None) if kind else ("none", False, None)
    try:
        blank = bool(fmt.MediaHeuristicallyBlank)
    except Exception:
        blank = False
    seconds = None
    if blank:
        try:
            free = int(fmt.FreeSectorsOnMedia)  # 75 sectors are a second of audio
            seconds = free / 75 if free > 0 else None
        except Exception:
            seconds = None
    return ("blank" if blank else "used"), kind == CDRW, seconds


# What IMAPI2 says it's doing (IMAPI_FORMAT2_TAO_WRITE_ACTION, IMAPI_FORMAT2_DATA_WRITE_ACTION).
TAO_ACTIONS = {0: "unknown", 1: "preparing", 2: "writing", 3: "finishing"}
DATA_ACTIONS = {0: "checking the disc", 1: "formatting", 2: "getting the drive ready", 3: "calibrating the laser",
                4: "writing", 5: "finishing", 6: "done", 7: "verifying"}


class Progress:
    """Turns IMAPI2's Update events into one 0..1 figure for the whole disc, and notes them in
    the burn log about once a second (IMAPI2 prints nothing, so this is all there is to see)."""

    def __init__(self, durations: list[float], report, cancel: threading.Event, log=None, actions=TAO_ACTIONS):
        self.durations = durations
        self.report = report
        self.cancel = cancel
        self.index = 0  # which track is being written (0-based)
        self.log = log
        self.actions = actions
        self.logged: tuple[float, int] | None = None  # (when, last sector written) at the last log line

    def update(self, source, args) -> None:
        try:
            ev = dispatch_of(args)
            start, count, last = ev.StartLba, ev.SectorCount, ev.LastWrittenLba
            fraction = (last - start) / count if count else 0.0
        except Exception:
            ev, fraction = None, 0.0
        if ev is not None and self.log is not None:
            self.note(ev)
        self.report(overall(self.durations, self.index, fraction))
        if self.cancel.is_set():  # IMAPI2 lets you cancel from inside its own progress event
            try:
                source.CancelAddTrack()
            except Exception:
                with contextlib.suppress(Exception):
                    source.CancelWrite()


    def note(self, ev, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if self.logged is not None and now - self.logged[0] < 1.0:
            return
        parts = []

        def get(name):
            try:
                return getattr(ev, name)
            except Exception:  # not every kind of event has every figure
                return None

        action = get("CurrentAction")
        if action is not None:
            parts.append(self.actions.get(int(action), f"action {action}"))
        track = get("CurrentTrackNumber")
        if track:
            parts.append(f"track {track}")
        last, start, count = get("LastWrittenLba"), get("StartLba"), get("SectorCount")
        if last is not None and count:
            parts.append(f"sector {last - (start or 0)} of {count}")
        if last is not None and self.logged is not None and now > self.logged[0] and last >= self.logged[1]:
            parts.append(f"about {(last - self.logged[1]) / (now - self.logged[0]) / 75:.1f}x")  # 75 sectors a second is 1x
        used, total = get("UsedSystemBuffer"), get("TotalSystemBuffer")
        if used is not None and total:
            parts.append(f"buffer {100 * used // total}% full")
        self.logged = (now, last if last is not None else (self.logged[1] if self.logged else 0))
        self.log("IMAPI2: " + (", ".join(parts) or "busy"))


def dispatch_of(obj):
    import win32com.client

    return win32com.client.Dispatch(obj)


def events_for(progress: Progress):
    class Events:
        def OnUpdate(self, source, args):  # noqa: N802 - the name IMAPI2's event interface uses
            progress.update(dispatch_of(source), args)

    return Events


def stream_of(path: Path):
    """An IStream holding a file's bytes, which is what IMAPI2 takes."""
    import pythoncom

    stream = pythoncom.CreateStreamOnHGlobal()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(4 * 1024 * 1024)
            if not chunk:
                break
            stream.Write(chunk)
    stream.Seek(0, pythoncom.STREAM_SEEK_SET)
    return stream


def file_stream(path: Path):
    """An IStream reading a file where it is (a disc image can be 700 MB), or failing that, a copy
    in memory (stream_of)."""
    try:
        from win32com.shell import shell
        from win32com.storagecon import STGM_READ, STGM_SHARE_DENY_WRITE

        return shell.SHCreateStreamOnFileEx(str(path), STGM_READ | STGM_SHARE_DENY_WRITE, 0, False, None)
    except Exception:
        return stream_of(path)


class WindowsBurner:
    audio_format = "raw"  # 44.1 kHz 16-bit stereo, whole 2352-byte sectors, no header
    verifies_itself = False

    def available(self) -> tuple[bool, str]:
        try:
            with com():
                dispatch("IMAPI2.MsftDiscMaster2")
            return True, ""
        except ImportError:
            return False, "BurnIT is missing its Windows parts (pywin32). Reinstall BurnIT."
        except Exception:
            return False, "Windows’ disc burning service (IMAPI2) isn’t available."

    def drives(self) -> list[Drive]:
        try:
            with com():
                found = []
                for letter, rec in recorders():
                    media, rewritable, seconds = media_of(rec)
                    name = f"{letter} {str(rec.VendorId).strip()} {str(rec.ProductId).strip()}".strip()
                    found.append(Drive(id=letter, name=name, media=media, rewritable=rewritable, capacity=seconds))
                return found
        except Exception:
            return []

    def close_tray(self, drive_id: str) -> None:
        with com(), contextlib.suppress(Exception):
            find_recorder(drive_id).CloseTray()
        import time

        time.sleep(4)

    def eject(self, drive_id: str) -> None:
        with com(), contextlib.suppress(Exception):
            find_recorder(drive_id).EjectMedia()

    def erase(self, drive_id: str, progress, cancel: threading.Event, log=None) -> None:
        log = log or (lambda line: None)
        log(f"IMAPI2: quick erase of the disc in {drive_id}")
        with com():
            rec = find_recorder(drive_id)
            eraser = dispatch("IMAPI2.MsftDiscFormat2Erase")
            eraser.Recorder = rec
            eraser.ClientName = "BurnIT"
            eraser.FullErase = False
            try:
                eraser.EraseMedia()
            except Exception as e:
                log(f"IMAPI2: erasing failed with error 0x{hresult(e):08X}")
                raise EngineError("burn", f"Wiping the disc failed (0x{hresult(e):08X}).") from e
        log("IMAPI2: erased")
        progress(1.0)

    def cd_text(self) -> tuple[bool, str]:
        return False, "Windows’ burning service (IMAPI2) can’t write song names onto a disc."

    def burn(self, drive_id: str, items: list[BurnItem], mode: str, speed: str, verify: bool,
             eject: bool, label: str, progress, cancel: threading.Event, log=None, cd_text: bool = False) -> None:
        import win32com.client

        log = log or (lambda line: None)
        with com():
            rec = find_recorder(drive_id)
            rec.AcquireExclusiveAccess(True, "BurnIT")
            try:
                which = f" ({str(rec.VendorId).strip()} {str(rec.ProductId).strip()}, firmware {str(rec.ProductRevision).strip()})"
            except Exception:
                which = ""
            what = {"mp3": f"{len(items)} files", "iso": f"the disc image {Path(items[0].path).name}"}.get(
                mode, f"{len(items)} tracks")
            log(f"IMAPI2: burning {what} on {drive_id}{which}")
            try:
                if mode == "iso":
                    self._burn_image(rec, Path(items[0].path), speed, progress, cancel, win32com.client, log)
                elif mode == "mp3":
                    self._burn_data(rec, items, speed, label, progress, cancel, win32com.client, log)
                else:
                    self._burn_audio(rec, items, speed, progress, cancel, win32com.client, log)
            except Cancelled:
                log("IMAPI2: cancelled")
                raise
            except EngineError as e:
                log(f"IMAPI2: {e.message}")
                raise
            except Exception as e:
                log(f"IMAPI2: stopped with error 0x{hresult(e):08X} ({e})")
                if cancel.is_set():
                    raise Cancelled() from e
                raise EngineError("burn", f"The drive stopped (IMAPI2 error 0x{hresult(e):08X}).") from e
            finally:
                with contextlib.suppress(Exception):
                    rec.ReleaseExclusiveAccess()
            if eject:
                with contextlib.suppress(Exception):
                    rec.EjectMedia()

    def _burn_audio(self, rec, items, speed, progress, cancel, client, log) -> None:
        tracker = Progress([i.duration for i in items], progress, cancel, log, TAO_ACTIONS)
        tao = client.DispatchWithEvents("IMAPI2.MsftDiscFormat2TrackAtOnce", events_for(tracker))
        tao.Recorder = rec
        tao.ClientName = "BurnIT"
        tao.BufferUnderrunFreeDisabled = False
        tao.DoNotFinalizeMedia = False
        if SPEEDS.get(speed):
            with contextlib.suppress(Exception):
                tao.SetWriteSpeed(75 * SPEEDS[speed], False)  # 1x CD = 75 sectors a second
        tao.PrepareMedia()
        try:
            for index, item in enumerate(items):
                if cancel.is_set():
                    raise Cancelled()
                tracker.index = index
                log(f"IMAPI2: adding track {index + 1}")
                tao.AddAudioTrack(stream_of(Path(item.path)))
        finally:
            log("IMAPI2: closing the disc")
            tao.ReleaseMedia()  # closes the disc so it plays in any CD player
        log("IMAPI2: finished")
        progress(1.0)

    def _burn_data(self, rec, items, speed, label, progress, cancel, client, log) -> None:
        image = dispatch("IMAPI2FS.MsftFileSystemImage")
        image.ChooseImageDefaults(rec)
        image.FileSystemsToCreate = FS_ISO9660 | FS_JOLIET
        image.VolumeName = "".join(c for c in label if c.isalnum() or c in " _")[:16].strip() or "BurnIT"
        image.Root.AddTree(str(Path(items[0].path).parent), False)
        result = image.CreateResultImage()
        tracker = Progress([1.0], progress, cancel, log, DATA_ACTIONS)
        writer = client.DispatchWithEvents("IMAPI2.MsftDiscFormat2Data", events_for(tracker))
        writer.Recorder = rec
        writer.ClientName = "BurnIT"
        writer.ForceMediaToBeClosed = True
        if SPEEDS.get(speed):
            with contextlib.suppress(Exception):
                writer.SetWriteSpeed(75 * SPEEDS[speed], False)
        writer.Write(result.ImageStream)
        log("IMAPI2: finished")
        progress(1.0)

    def _burn_image(self, rec, path: Path, speed, progress, cancel, client, log) -> None:
        """An .iso as it is: its 2048-byte sectors are what IMAPI2 writes to a data disc."""
        tracker = Progress([1.0], progress, cancel, log, DATA_ACTIONS)
        writer = client.DispatchWithEvents("IMAPI2.MsftDiscFormat2Data", events_for(tracker))
        writer.Recorder = rec
        writer.ClientName = "BurnIT"
        writer.ForceMediaToBeClosed = True
        if SPEEDS.get(speed):
            with contextlib.suppress(Exception):
                writer.SetWriteSpeed(75 * SPEEDS[speed], False)
        writer.Write(file_stream(path))
        log("IMAPI2: finished")
        progress(1.0)


# ---------------------------------------------------------------------- reading discs

IOCTL_CDROM_READ_TOC = 0x00024000
IOCTL_CDROM_RAW_READ = 0x0002403E
CDDA = 2
GENERIC_READ = 0x80000000
FILE_SHARE_READ, FILE_SHARE_WRITE = 1, 2
OPEN_EXISTING = 3
INVALID_HANDLE = ctypes.c_void_p(-1).value
SESSION_GAP = 11400  # sectors between an Enhanced CD's music session and its data session
READ_SECTORS = 20  # per request; drives cap each read at around 64 KB


class TRACK_DATA(ctypes.Structure):  # noqa: N801 - Windows' own names
    _fields_ = [("Reserved", ctypes.c_ubyte), ("ControlAdr", ctypes.c_ubyte), ("TrackNumber", ctypes.c_ubyte),
                ("Reserved1", ctypes.c_ubyte), ("Address", ctypes.c_ubyte * 4)]


class CDROM_TOC(ctypes.Structure):  # noqa: N801
    _fields_ = [("Length", ctypes.c_ubyte * 2), ("FirstTrack", ctypes.c_ubyte), ("LastTrack", ctypes.c_ubyte),
                ("TrackData", TRACK_DATA * 100)]


class RAW_READ_INFO(ctypes.Structure):  # noqa: N801
    _fields_ = [("DiskOffset", ctypes.c_longlong), ("SectorCount", ctypes.c_ulong), ("TrackMode", ctypes.c_int)]


def msf_to_lba(address) -> int:
    return (address[1] * 60 + address[2]) * 75 + address[3] - 150


def toc_tracks(toc: CDROM_TOC) -> list[tuple[int, int, int]]:
    """Audio tracks as (number, first sector, sector count). Data tracks are skipped."""
    count = toc.LastTrack - toc.FirstTrack + 1
    entries = [toc.TrackData[i] for i in range(count + 1)]  # the extra entry is the lead-out
    tracks = []
    for here, after in zip(entries, entries[1:]):
        if here.ControlAdr & 0x04:  # data track
            continue
        start, end = msf_to_lba(here.Address), msf_to_lba(after.Address)
        if after.ControlAdr & 0x04 and after.TrackNumber != 0xAA:
            # An Enhanced CD: the music session ends, then the gap before the data session
            # (its lead-out and lead-in, 11,400 sectors) isn't part of the last song.
            end -= SESSION_GAP
        if end > start:
            tracks.append((here.TrackNumber, start, end - start))
    return tracks


def wav_header(data_bytes: int) -> bytes:
    return (b"RIFF" + struct.pack("<I", 36 + data_bytes) + b"WAVEfmt " +
            struct.pack("<IHHIIHH", 16, 1, 2, 44100, 44100 * 4, 4, 16) + b"data" + struct.pack("<I", data_bytes))


class WindowsReader:
    def available(self) -> tuple[bool, str]:
        return True, ""

    def _open(self, drive_id: str):
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateFileW.restype = ctypes.c_void_p
        handle = kernel32.CreateFileW(f"\\\\.\\{drive_id.rstrip(':')}:", GENERIC_READ,
                                      FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
        if handle in (None, INVALID_HANDLE):
            raise EngineError("disc", f"Couldn’t open drive {drive_id}.")
        return handle

    def _toc(self, handle) -> CDROM_TOC:
        kernel32 = ctypes.windll.kernel32
        toc = CDROM_TOC()
        returned = ctypes.c_ulong(0)
        ok = kernel32.DeviceIoControl(ctypes.c_void_p(handle), IOCTL_CDROM_READ_TOC, None, 0,
                                      ctypes.byref(toc), ctypes.sizeof(toc), ctypes.byref(returned), None)
        if not ok:
            raise EngineError("disc", "There’s no readable disc in the drive.")
        return toc

    def read(self, drive_id: str) -> list[DiscTrack]:
        handle = self._open(drive_id)
        try:
            tracks = toc_tracks(self._toc(handle))
        finally:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
        if not tracks:
            raise EngineError("disc", "There’s no music on this disc that BurnIT can read.")
        return [DiscTrack(number=n, duration=count / 75.0, title=f"Track {n}") for n, _start, count in tracks]

    def extract(self, drive_id: str, track: DiscTrack, workdir: Path, progress, cancel: threading.Event) -> Path:
        kernel32 = ctypes.windll.kernel32
        handle = self._open(drive_id)
        dest = workdir / f"track{track.number:02d}.wav"
        try:
            found = {n: (start, count) for n, start, count in toc_tracks(self._toc(handle))}
            if track.number not in found:
                raise EngineError("disc", "That track isn’t on the disc in the drive. Is it the same CD?")
            start, count = found[track.number]
            buf = ctypes.create_string_buffer(READ_SECTORS * SECTOR)
            returned = ctypes.c_ulong(0)
            with open(dest, "wb") as out:
                out.write(wav_header(count * SECTOR))
                done = 0
                while done < count:
                    if cancel.is_set():
                        raise Cancelled()
                    n = min(READ_SECTORS, count - done)
                    info = RAW_READ_INFO((start + done) * 2048, n, CDDA)  # the offset is counted in 2048-byte units
                    ok = kernel32.DeviceIoControl(ctypes.c_void_p(handle), IOCTL_CDROM_RAW_READ, ctypes.byref(info),
                                                  ctypes.sizeof(info), buf, n * SECTOR, ctypes.byref(returned), None)
                    if not ok:
                        raise EngineError("disc", f"Couldn’t read track {track.number}. Clean the disc and retry.")
                    out.write(buf.raw[: n * SECTOR])
                    done += n
                    progress(done / count)
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
        return dest

    def check(self, drive_id: str, expected: list[float], files: list[tuple[str, int]], mode: str,
              cancel: threading.Event, log=None) -> None:
        log = log or (lambda line: None)
        if mode == "mp3":
            problem = compare_files(self._files_on(drive_id, cancel, log), files)
            if problem:
                raise EngineError("verify", problem)
            return
        handle = None
        for _ in range(8):  # the drive can take a few seconds to settle after burning
            try:
                handle = self._open(drive_id)
                found = toc_tracks(self._toc(handle))
                if found:
                    break
            except EngineError:
                pass
            if handle is not None:
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
                handle = None
            if cancel.wait(2.5):
                raise Cancelled()
        if handle is None:
            raise EngineError("verify", "The disc doesn’t read back at all: Windows can’t see any tracks on it.")
        try:
            tracks = [DiscTrack(number=n, duration=count / 75.0) for n, _start, count in found]
            log("Read back: " + ", ".join(f"track {t.number} {clock(t.duration)}" for t in tracks))
            problem = compare_tracks(tracks, expected)
            if problem:
                raise EngineError("verify", problem)
            # A quick read test: a couple of seconds at the start, middle and end of each track.
            deadline = time.monotonic() + CHECK_SECONDS
            buf = ctypes.create_string_buffer(READ_SECTORS * SECTOR)
            for n, start, count in found:
                for at in spots(count / 75.0):
                    if cancel.is_set():
                        raise Cancelled()
                    if time.monotonic() > deadline:
                        log(f"Out of time for the read test: stopped at track {n}.")
                        return
                    first = start + int(at * 75)
                    want = min(int(SPOT * 75), start + count - first)
                    if not self._raw(handle, first, want, buf):
                        raise EngineError("verify", f"Track {n} wouldn’t read back {where(at, count / 75.0)}.")
                    log(f"Read track {n} at {clock(at)}: fine")
        finally:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))

    def _raw(self, handle, first: int, count: int, buf) -> bool:
        """Read count audio sectors from sector first. False if the drive couldn't."""
        kernel32 = ctypes.windll.kernel32
        returned = ctypes.c_ulong(0)
        done = 0
        while done < count:
            n = min(READ_SECTORS, count - done)
            info = RAW_READ_INFO((first + done) * 2048, n, CDDA)  # the offset is counted in 2048-byte units
            if not kernel32.DeviceIoControl(ctypes.c_void_p(handle), IOCTL_CDROM_RAW_READ, ctypes.byref(info),
                                            ctypes.sizeof(info), buf, n * SECTOR, ctypes.byref(returned), None):
                return False
            done += n
        return True

    def _files_on(self, drive_id: str, cancel: threading.Event, log) -> dict[str, int]:
        """The files on an MP3 disc, through its drive letter (Windows mounts it after burning)."""
        root = Path(drive_id.rstrip("\\:") + ":\\")
        for _ in range(8):
            try:
                found = {p.name: p.stat().st_size for p in root.iterdir() if p.is_file()}
                if found:
                    log(f"Read back from {root}: {len(found)} files")
                    return found
            except OSError:
                pass
            if cancel.wait(2.5):
                raise Cancelled()
        raise EngineError("verify", "The disc doesn’t read back: Windows can’t see any files on it.")
