"""Everything BurnIT does with ffmpeg: keeping downloads, making CD audio and MP3s, short
clips for the burn screen, and snippets for spinning a disc by hand.

ffmpeg comes bundled (the imageio-ffmpeg package ships a build for each system), so there
is nothing for the user to install.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zlib
from pathlib import Path
from typing import Callable

from .engines import Cancelled, EngineError
from .storage import replace

CD_RATE = 44100
SECTOR = 2352  # bytes in one CD audio sector: 1/75 of a second of 16-bit stereo
MIN_TRACK = 4  # seconds: the shortest track a CD may have

# Lossy audio is kept exactly as it came, in a plain audio-only file of the kind each codec
# plays in: (extension, ffmpeg format, extra options). Everything YouTube sends is one of these.
KEEP = {
    "opus": (".webm", "webm", []),
    "vorbis": (".webm", "webm", []),
    "aac": (".m4a", "mp4", ["-movflags", "+faststart"]),  # whole, not in pieces: it can start straight away
    "mp3": (".mp3", "mp3", []),
}


def find_ffmpeg() -> str | None:
    override = os.environ.get("BURNIT_FFMPEG")
    if override and Path(override).is_file():
        return override
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # not installed, or no build for this system
        return shutil.which("ffmpeg")


def hidden_window() -> dict:
    """Keep Windows from flashing a console window for every ffmpeg or yt-dlp run."""
    if sys.platform == "win32":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


class Ffmpeg:
    def __init__(self, exe: str | None = None):
        self.exe = exe or find_ffmpeg()

    @property
    def available(self) -> bool:
        return bool(self.exe)

    # ------------------------------------------------------------------ running

    def run(
        self,
        args: list[str],
        duration: float = 0.0,
        progress: Callable[[float], None] | None = None,
        cancel: threading.Event | None = None,
        timeout: float = 3600,
        loglevel: str = "error",
    ) -> str:
        """Run ffmpeg, report progress 0..1 from its -progress output, and return stderr."""
        if not self.exe:
            raise EngineError("engine", "ffmpeg is missing, so audio can't be converted.")
        cmd = [self.exe, "-hide_banner", "-nostdin", "-loglevel", loglevel, "-progress", "pipe:1", "-nostats", *args]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    encoding="utf-8", errors="replace", **hidden_window())
        except OSError as e:  # quarantined by antivirus, say: a problem to show, never a quiet "cancelled"
            raise EngineError("engine", f"ffmpeg couldn’t start ({e.strerror or e}).") from e
        errors: list[str] = []
        reader = threading.Thread(target=lambda: errors.extend(proc.stderr), daemon=True)
        reader.start()
        stopped: list[str] = []

        def watch() -> None:  # ffmpeg can block without a word: a file still coming down from the
            deadline = time.monotonic() + timeout  # cloud, a sleeping network drive, a scratched CD
            while proc.poll() is None:
                if cancel is not None and cancel.is_set():
                    stopped.append("cancel")
                elif time.monotonic() > deadline:
                    stopped.append("timeout")
                else:
                    if cancel is not None:
                        cancel.wait(0.25)
                    else:
                        time.sleep(0.25)
                    continue
                proc.kill()
                return

        threading.Thread(target=watch, daemon=True).start()
        try:
            for line in proc.stdout:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                key, _, value = line.strip().partition("=")
                if key in ("out_time_us", "out_time_ms") and duration > 0 and progress is not None:
                    try:
                        seconds = int(value) / 1_000_000  # both are microseconds, despite the name
                    except ValueError:
                        continue
                    progress(max(0.0, min(1.0, seconds / duration)))
            proc.wait()  # never long: the watch above ends it at the deadline
            if stopped and proc.returncode != 0:
                if stopped[0] == "cancel":
                    raise Cancelled()
                raise EngineError("engine", "ffmpeg stopped responding, so it was stopped. Try again.")
        except BaseException:
            if proc.poll() is None:
                proc.kill()
                proc.wait()  # gone before anything tidies its output away (Windows holds the file open)
            raise
        reader.join(timeout=2)
        text = "".join(errors)
        if proc.returncode != 0:
            lines = [ln for ln in text.strip().splitlines() if ln.strip()]
            last = lines[-1] if lines else f"exit code {proc.returncode}"
            raise EngineError("engine", f"Converting the audio failed: {last[:200]}")
        return text

    def output(self, args: list[str], timeout: float = 120) -> bytes:
        """Run ffmpeg and return what it writes to stdout."""
        if not self.exe:
            raise EngineError("engine", "ffmpeg is missing.")
        cmd = [self.exe, "-hide_banner", "-nostdin", "-loglevel", "error", *args]
        result = subprocess.run(cmd, capture_output=True, timeout=timeout, **hidden_window())
        if result.returncode != 0:
            raise EngineError("engine", result.stderr.decode("utf-8", "replace").strip()[-200:] or "ffmpeg failed")
        return result.stdout

    def duration(self, path: Path) -> float:
        """Length of an audio file in seconds, from ffmpeg's own report."""
        return self.probe(path)["duration"]

    def probe(self, path: Path) -> dict:
        """What ffmpeg says about a file: {"duration", "title", "artist", "audio", "codec", "picture"}
        (audio: it has sound; codec: its first sound's, such as "opus" or "mp3"; picture: which of
        its pictures is the song's own artwork, or -1)."""
        empty = {"duration": 0.0, "title": "", "artist": "", "audio": False, "codec": "", "picture": -1}
        if not self.exe:
            return empty
        try:
            result = subprocess.run([self.exe, "-hide_banner", "-nostdin", "-i", str(path)],
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=60, **hidden_window())
        except (OSError, subprocess.SubprocessError):
            return empty
        return parse_probe(result.stderr)

    def square_picture(self, src: Path, dest: Path, size: int, stream: int = 0, letterboxed: bool = False,
                       whole: bool = False) -> None:
        """A picture (or a song file's artwork: its stream-th picture) cut square from the middle,
        size pixels across, as a JPEG at dest. letterboxed: a 4:3 picture is a 16:9 one with black
        bars above and below (as YouTube's smaller thumbnails are), and they're cut off first.
        whole: refuse a damaged picture (a download cut short) instead of filling in what's missing."""
        trim = "crop=iw:'if(between(ih/iw,0.74,0.76),iw*9/16,ih)'," if letterboxed else ""
        strict = ["-err_detect", "explode"] if whole else []
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.stem + ".part.jpg")
        try:
            self.run(["-y", *strict, "-i", str(src), "-map", f"0:v:{int(stream)}", "-frames:v", "1",
                      "-vf", f"{trim}crop='min(iw,ih)':'min(iw,ih)',scale={int(size)}:{int(size)}",
                      "-pix_fmt", "yuvj420p", "-update", "1", "-f", "image2", str(tmp)], timeout=60)
            replace(tmp, dest)
        except (EngineError, OSError, subprocess.SubprocessError) as e:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise EngineError("file", "That isn’t a picture BurnIT can read.") from e

    # ------------------------------------------------------------------ conversions

    def store(self, src: Path, dest: Path, duration: float = 0.0, progress=None, cancel=None) -> dict | None:
        """A download, a music file or a song off a CD, into the cache. Returns its loudness, like to_flac.

        Lossy audio (Opus, Vorbis, AAC, MP3) is kept as it came: FLAC would make it about seven
        times bigger and sound no better, as it can't bring back what the lossy codec left out.
        Anything else (lossless, or rare) becomes CD-quality FLAC. dest's extension is replaced
        by the one the audio ends up in.
        """
        kept = KEEP.get(self.probe(src)["codec"])
        if kept:
            try:
                return self._keep(src, dest.with_suffix(kept[0]), kept[1], kept[2], duration, progress, cancel)
            except EngineError:
                pass  # an odd file that won't go into a plain container as it is: FLAC, as before
        return self.to_flac(src, dest.with_suffix(".flac"), duration, progress, cancel)

    def _keep(self, src: Path, dest: Path, fmt: str, extra: list[str], duration: float, progress, cancel) -> dict | None:
        """Copy the sound out untouched (no video, cover art or tags), measuring its loudness on the way."""
        tmp = dest.with_name(f"{dest.name}.{uuid.uuid4().hex[:8]}.part")  # see to_flac
        try:
            text = self.run(["-y", "-i", str(src), "-map", "0:a:0", "-map_metadata", "-1", "-c:a", "copy", *extra,
                             "-f", fmt, str(tmp),
                             "-map", "0:a:0", "-af", "ebur128=peak=sample:framelog=quiet", "-f", "null", "-"],
                            duration, progress, cancel, loglevel="info")
            os.replace(tmp, dest)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return parse_ebur128(text)

    def to_flac(self, src: Path, dest: Path, duration: float = 0.0, progress=None, cancel=None) -> dict | None:
        """Any audio (or a video's soundtrack) -> 44.1 kHz 16-bit stereo FLAC for the cache.

        Measures the loudness on the way through (EBU R128), so levelling the volume at burn
        time is a single, plain gain change. Returns {"lufs": ..., "peak": ...} or None.
        """
        # Its own name each time: a copy stopped (its track removed) and started again at once
        # mustn't tidy away the new one's file.
        tmp = dest.with_name(f"{dest.name}.{uuid.uuid4().hex[:8]}.part")
        try:
            text = self.run(["-y", "-i", str(src), "-map", "0:a:0", "-vn", "-af", "ebur128=peak=sample:framelog=quiet",
                             "-ac", "2", "-ar", str(CD_RATE), "-sample_fmt", "s16", "-c:a", "flac",
                             "-compression_level", "5", "-f", "flac", str(tmp)],
                            duration, progress, cancel, loglevel="info")
            os.replace(tmp, dest)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)  # half a song left behind would only take up room
            except OSError:
                pass  # cleared at the next start
            raise
        return parse_ebur128(text)

    def measure(self, src: Path, cancel=None) -> dict | None:
        """Loudness of a file that was cached before measuring was added."""
        try:
            text = self.run(["-i", str(src), "-af", "ebur128=peak=sample:framelog=quiet", "-f", "null", "-"],
                            cancel=cancel, loglevel="info")
        except EngineError:
            return None
        return parse_ebur128(text)

    def to_cd_audio(self, src: Path, dest: Path, fmt: str, gain: float = 0.0, duration: float = 0.0,
                    progress=None, cancel=None) -> None:
        """Make the audio for one CD track: 44.1 kHz, 16-bit, stereo.

        fmt is what the burner wants: "wav", "aiff" (macOS) or "raw" (Windows IMAPI2, which also
        needs whole 2352-byte sectors, so raw files are padded with silence).
        gain is in dB, from gain_for(); 0 leaves the volume alone.
        """
        codec = {"wav": ("pcm_s16le", "wav"), "aiff": ("pcm_s16be", "aiff"), "raw": ("pcm_s16le", "s16le")}[fmt]
        # A CD track must be at least 4 seconds long: a shorter sound is padded with silence.
        filters = ([f"volume={gain:.2f}dB"] if abs(gain) >= 0.05 else []) + [f"apad=whole_dur={MIN_TRACK}"]
        args = ["-y", "-i", str(src), "-map", "0:a:0", "-vn", "-af", ",".join(filters),
                "-ac", "2", "-ar", str(CD_RATE), "-c:a", codec[0], "-f", codec[1], str(dest)]
        self.run(args, duration, progress, cancel)
        if fmt == "raw":
            pad_to_sector(dest)

    def to_mp3(self, src: Path, dest: Path, title: str, artist: str, number: int, album: str,
               gain: float = 0.0, duration: float = 0.0, progress=None, cancel=None) -> None:
        args = ["-y", "-i", str(src), "-map", "0:a:0", "-vn", *volume_filter(gain),
                "-ac", "2", "-ar", str(CD_RATE), "-c:a", "libmp3lame", "-b:a", "320k", "-id3v2_version", "3",
                "-metadata", f"title={title}", "-metadata", f"artist={artist}",
                "-metadata", f"album={album}", "-metadata", f"track={number}", str(dest)]
        self.run(args, duration, progress, cancel)

    def make_clip(self, src: Path, dest: Path, duration: float, length: float = 14.0) -> None:
        """A short bit from about a third of the way in (often near a chorus), faded at both ends."""
        start = max(0.0, min(duration * 0.35, duration - length - 1)) if duration > length + 2 else 0.0
        length = min(length, duration) if duration > 0 else length
        fade_out = max(0.0, length - 2.0)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        self.run(["-y", "-ss", f"{start:.2f}", "-t", f"{length:.2f}", "-i", str(src),
                  "-af", f"afade=t=in:st=0:d=1.2,afade=t=out:st={fade_out:.2f}:d=2",
                  "-ac", "2", "-ar", str(CD_RATE), "-c:a", "pcm_s16le", "-f", "wav", str(tmp)])
        os.replace(tmp, dest)

    def snippet(self, src: Path, start: float, length: float = 30.0) -> bytes:
        """A light mono WAV of part of a track, for scratching a disc by hand."""
        return self.output(["-ss", f"{max(0.0, start):.2f}", "-t", f"{length:.2f}", "-i", str(src),
                            "-ac", "1", "-ar", "22050", "-c:a", "pcm_s16le", "-f", "wav", "pipe:1"])

    def synth(self, dest: Path, seed: str, seconds: float, opus: bool = False) -> None:
        """A little made-up tune, so the demo has real audio to play and burn.
        opus: as a .webm of Opus, the way YouTube sends it, rather than FLAC."""
        h = zlib.crc32(seed.encode("utf-8"))
        base = 196.0 * 2 ** ((h % 7) / 12)
        tempo = 3.0 + (h >> 3) % 3  # notes per second
        pattern = [(0, 4, 7, 12, 7, 4, 7, 11), (0, 3, 7, 10, 12, 10, 7, 3), (0, 7, 4, 12, 7, 16, 12, 7)][(h >> 5) % 3]
        note = "+".join(f"eq(k,{i})*{n}" for i, n in enumerate(pattern))
        roots = (0, 9, 5, 7) if (h >> 7) % 2 else (0, 5, 7, 5)
        root = "+".join(f"eq(r,{i})*{n}" for i, n in enumerate(roots))
        loop = 8.0 * 4 / tempo * 2  # two passes through the chords
        expr = (
            f"st(0,mod(floor(t*{tempo}),8));st(1,mod(floor(t*{tempo}/8),4));"
            f"st(2,{note.replace('k', 'ld(0)')});st(3,{root.replace('r', 'ld(1)')});"
            f"0.22*exp(-9*mod(t,1/{tempo}))*sin(2*PI*t*{base:.3f}*pow(2,(ld(2)+ld(3))/12))"
            f"+0.1*sin(PI*mod(t*{tempo}/8,1))*sin(2*PI*t*{base / 2:.3f}*pow(2,ld(3)/12))"
        )
        tmp = dest.with_name(dest.name + ".part")
        codec = (["-ar", "48000", "-c:a", "libopus", "-b:a", "128k", "-f", "webm"] if opus else
                 ["-ar", str(CD_RATE), "-sample_fmt", "s16", "-c:a", "flac", "-f", "flac"])
        self.run(["-y", "-f", "lavfi", "-i", f"aevalsrc=exprs='{expr}|{expr}':s={CD_RATE}:d={loop:.3f}",
                  "-af", f"aloop=loop=-1:size={int(loop * CD_RATE)},atrim=duration={seconds:.3f},"
                         f"afade=t=out:st={max(0.0, seconds - 3):.3f}:d=3",
                  "-ac", "2", *codec, str(tmp)],
                 seconds)
        os.replace(tmp, dest)


TARGET_LUFS = -14.0  # roughly what streaming services level music to
CEILING_DB = -1.0    # keep sample peaks at least this far below full scale


def gain_for(meta: dict | None) -> float:
    """dB to add so a track plays at the target loudness without clipping. 0 if unknown."""
    if not meta:
        return 0.0
    try:
        lufs, peak = float(meta["lufs"]), float(meta["peak"])
    except (KeyError, TypeError, ValueError):
        return 0.0
    if lufs < -60:  # (near) silence: leave it alone
        return 0.0
    gain = TARGET_LUFS - lufs
    gain = min(gain, CEILING_DB - peak)  # only as loud as the peaks allow
    return round(max(-12.0, min(12.0, gain)), 2)


def volume_filter(gain: float) -> list[str]:
    return ["-af", f"volume={gain:.2f}dB"] if abs(gain) >= 0.05 else []


def parse_duration(text: str) -> float:
    # At the start of its own line: a file called "Mix Duration: 01:00:00.flac" is named in the report too.
    m = re.search(r"^\s+Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text, re.M)
    if not m:
        return 0.0
    h, mnt, sec = m.groups()
    return int(h) * 3600 + int(mnt) * 60 + float(sec)


def _tags(lines: list[str], indent: int) -> dict[str, str]:
    """name : value lines at exactly this indent (deeper ones belong to chapters)."""
    tags: dict[str, str] = {}
    pattern = re.compile(r"^ {%d}([A-Za-z][A-Za-z_ ]*?)\s*:\s(.*)$" % indent)
    for line in lines:
        m = pattern.match(line)
        if m:
            tags.setdefault(m.group(1).strip().lower(), m.group(2).strip())
    return tags


def parse_probe(text: str) -> dict:
    """The length, the song's own title and artist tags, and whether there's any sound, from `ffmpeg -i`."""
    head, _, streams = text.partition("\n  Stream #")  # the file's own tags come before its streams'
    tags = _tags(head.splitlines(), 4)
    if not tags.get("title") and re.search(r"^Input #\d+, ogg,", head, re.M):
        # Ogg and Opus keep their tags with the sound itself: the first stream's.
        block = []
        for line in streams.splitlines()[1:]:
            if not line.startswith("    "):
                break
            block.append(line)
        tags = {**_tags(block, 6), **{k: v for k, v in tags.items() if v}}
    artist = tags.get("artist") or tags.get("album_artist") or tags.get("album artist") or ""
    sound = re.search(r"^\s+Stream #\d+:\d+.*?: Audio: ([a-z0-9_]+)", text, re.M)
    pictures = re.findall(r"^\s+Stream #\d+:\d+.*?: Video: .*$", text, re.M)
    artwork = next((i for i, line in enumerate(pictures) if line.rstrip().endswith("(attached pic)")), -1)
    return {"duration": parse_duration(text), "title": tags.get("title", ""), "artist": artist,
            "audio": bool(sound), "codec": sound.group(1) if sound else "", "picture": artwork}


def parse_ebur128(text: str) -> dict | None:
    """Integrated loudness and sample peak from ffmpeg's ebur128 summary."""
    summary = text[text.rfind("Summary:"):] if "Summary:" in text else ""
    m_i = re.search(r"\bI:\s*(-?[\d.]+|-inf)\s*LUFS", summary)
    m_p = re.search(r"Peak:\s*(-?[\d.]+|-inf)\s*dBFS", summary)
    if not m_i or not m_p:
        return None
    to_num = lambda v: -120.0 if v == "-inf" else float(v)  # noqa: E731
    return {"lufs": to_num(m_i.group(1)), "peak": to_num(m_p.group(1))}


def pad_to_sector(path: Path) -> None:
    """Raw CD audio must be whole sectors; pad the end with silence."""
    size = path.stat().st_size
    extra = (-size) % SECTOR
    if extra:
        with open(path, "ab") as f:
            f.write(b"\0" * extra)
