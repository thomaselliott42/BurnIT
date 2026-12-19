"""The real engines, tested without YouTube or a CD burner: parsing, choices, and fake tools."""

import ctypes
import os
import stat
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from burnit.audio import Ffmpeg, gain_for, parse_duration, parse_ebur128, parse_probe
from burnit.engines import BurnItem, Cancelled, EngineError, TrackInfo
from burnit.engines.alternatives import Candidate, choose, judge, queries
from burnit.engines.burners import linux, macos, overall
from burnit.engines.burners import windows as win
from burnit.engines.tools import deno_asset, expected_sum, version_tuple, ytdlp_asset
from burnit.engines.ytdlp import YtDlp, classify_error, clean_artist, info_from, is_playlist_link, video_id

FFMPEG = Ffmpeg()
needs_ffmpeg = pytest.mark.skipif(not FFMPEG.available, reason="ffmpeg isn't available")
posix_only = pytest.mark.skipif(os.name != "posix", reason="fake tools are shell scripts")


def fake_tool(folder: Path, name: str, body: str) -> Path:
    path = folder / name
    path.write_text(f"#!{sys.executable}\n" + textwrap.dedent(body))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


# ---------------------------------------------------------------------- finding another copy

def test_another_copy_skips_music_videos_and_live_versions_and_prefers_lyrics():
    cands = [
        Candidate("a", "Rick Astley - Never Gonna Give You Up (Official Music Video)", "Rick Astley", 213),
        Candidate("b", "Rick Astley - Never Gonna Give You Up (Live at Glastonbury 2023)", "BBC Music", 240),
        Candidate("c", "Never Gonna Give You Up", "Rick Astley - Topic", 213),
        Candidate("d", "Rick Astley - Never Gonna Give You Up (Lyrics)", "7clouds", 214),
        Candidate("e", "Never Gonna Give You Up (Cover)", "Someone", 210),
    ]
    best, verdict = choose(cands, "Never Gonna Give You Up", "Rick Astley", 213)
    assert best.id == "d" and verdict.kind == "lyric"
    assert choose(cands[:3], "Never Gonna Give You Up", "Rick Astley", 213)[0].id == "c"  # no lyrics: studio audio
    assert choose(cands[:2], "Never Gonna Give You Up", "Rick Astley", 213) is None  # only bad ones: none


@pytest.mark.parametrize("title, verdict", [
    ("Oasis - Live Forever (Lyrics)", True),                       # "live" is the song's own name
    ("Oasis - Live Forever (Live at Knebworth 1996)", False),
    ("Oasis - Live Forever (Official HD Remastered Video)", False),
    ("Oasis - Live Forever (Remastered)", True),
    ("Oasis - Live Forever (Sped Up)", False),
    ("Oasis - Live Forever 10 hours", False),
    ("Oasis - Wonderwall (Lyrics)", False),                        # a different song
])
def test_judging_candidates(title, verdict):
    assert judge(Candidate("x", title, "Oasis", 276), "Live Forever", "Oasis", 276).ok is verdict


def test_another_copy_must_be_about_the_same_length():
    c = Candidate("x", "Song Name (Lyrics)", "Artist", 400)
    assert not judge(c, "Song Name", "Artist", 200).ok
    assert judge(c, "Song Name", "Artist", 390).ok


def test_search_queries_ask_for_lyrics_first():
    q = queries("Rick Astley - Never Gonna Give You Up (Official Video)", "Rick Astley - Topic")
    assert q[0] == "Rick Astley Never Gonna Give You Up lyrics"


# ---------------------------------------------------------------------- yt-dlp

def test_links():
    assert video_id("https://youtu.be/abcDEF123_-?si=x") == "abcDEF123_-"
    assert video_id("https://www.youtube.com/watch?v=xyz&list=PL1") == "xyz"
    assert video_id("https://www.youtube.com/shorts/s1") == "s1"
    assert is_playlist_link("https://www.youtube.com/playlist?list=PL123")
    assert not is_playlist_link("https://www.youtube.com/watch?v=x&list=RDx")  # one song from a Mix
    assert not is_playlist_link("https://youtu.be/x")


def test_reading_yt_dlp_metadata():
    info = info_from({"id": "dQw4w9WgXcQ", "title": "Rick Astley - Never Gonna Give You Up (Official Video)",
                      "channel": "RickAstleyVEVO", "duration": 213})
    assert info == TrackInfo("https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                             "Rick Astley - Never Gonna Give You Up (Official Video)", "RickAstley", 213.0, "dQw4w9WgXcQ")
    music = info_from({"id": "x1", "title": "whatever", "track": "Song", "artist": "Band", "duration": None})
    assert (music.title, music.artist, music.duration) == ("Song", "Band", 0.0)
    assert info_from({"id": "x2", "title": "[Private video]"}) is None
    assert clean_artist("Some Band - Topic") == "Some Band"


@pytest.mark.parametrize("stderr, kind", [
    ("ERROR: [youtube] abc: Private video. Sign in if you've been granted access", "private"),
    ("ERROR: [youtube] abc: The uploader has not made this video available in your country", "region"),
    ("ERROR: [youtube] abc: Sign in to confirm your age. This video may be inappropriate", "unavailable"),
    ("ERROR: [youtube] abc: Sign in to confirm you’re not a bot", "engine"),
    ("ERROR: [youtube] abc: Video unavailable. This video has been removed by the uploader", "unavailable"),
    ("ERROR: Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>", "network"),
    ("ERROR: [youtube] abc: Requested format is not available", "engine"),
    ("WARNING: [youtube] n challenge solving failed\nERROR: something", "engine"),
])
def test_yt_dlp_errors_become_problems_the_user_can_fix(stderr, kind):
    assert classify_error(stderr)[0] == kind


class FakeTools:
    def __init__(self, folder: Path, exe: Path):
        self.ytdlp = exe
        self.deno = folder / "deno-missing"
        self.cache_dir = folder / "cache"


@needs_ffmpeg
@posix_only
def test_downloading_reports_progress_and_caches_flac(tmp_path):
    source = tmp_path / "song.wav"
    FFMPEG.synth(source.with_suffix(".flac"), "x", 6)
    FFMPEG.to_cd_audio(source.with_suffix(".flac"), source, "wav")
    exe = fake_tool(tmp_path, "yt-dlp", f"""
        import shutil, sys, time
        out = sys.argv[sys.argv.index("-o") + 1].replace("%(ext)s", "wav")
        for done in (0, 250000, 500000, 1000000):
            print("BURNIT", done, 1000000, "NA", flush=True)
            time.sleep(0.02)
        shutil.copy({str(source)!r}, out)
    """)
    yt = YtDlp(FakeTools(tmp_path, exe), FFMPEG, tmp_path / "work")
    seen = []
    dest = tmp_path / "abc.flac"
    meta = yt.download(TrackInfo("https://youtu.be/abc", "T", "A", 6.0, "abc"), dest, seen.append, threading.Event())
    assert dest.is_file() and FFMPEG.duration(dest) == pytest.approx(6.0, abs=0.1)
    assert seen[0] == 0 and 0.85 < max(seen) <= 1.0 and seen == sorted(seen)
    assert meta and "lufs" in meta
    work = tmp_path / "work"  # nothing left but yt-dlp's own temporary folder (see YtDlp._env), empty
    assert not work.exists() or [p.name for p in work.iterdir()] in ([], ["tmp"])
    assert not (work / "tmp").exists() or not any((work / "tmp").iterdir())


def probe_text(path: Path) -> str:
    return subprocess.run([FFMPEG.exe, "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr


def sound_hash(path: Path) -> str:
    """The sound's own bytes, whatever file they sit in."""
    return FFMPEG.output(["-i", str(path), "-map", "0:a:0", "-c", "copy", "-f", "streamhash", "-hash", "md5", "-"]).decode()


@needs_ffmpeg
def test_lossy_audio_is_kept_as_it_came_and_the_rest_becomes_flac(tmp_path):
    sine = ["-f", "lavfi", "-i", "sine=frequency=440:duration=5", "-ac", "2"]
    sources = {  # name: (how to make it, the extension it's kept as, its codec once kept)
        "a.webm": (["-c:a", "libopus", "-b:a", "128k"], ".webm", "opus"),    # what YouTube sends most
        "b.m4a": (["-c:a", "aac", "-b:a", "128k"], ".m4a", "aac"),           # and the rest of the time
        "c.opus": (["-c:a", "libopus"], ".webm", "opus"),
        "d.mp3": (["-c:a", "libmp3lame", "-b:a", "192k"], ".mp3", "mp3"),
        "e.ogg": (["-c:a", "libvorbis"], ".webm", "vorbis"),
        "f.wav": (["-c:a", "pcm_s16le"], ".flac", "flac"),
        "g.flac": (["-ar", "96000", "-sample_fmt", "s32", "-c:a", "flac"], ".flac", "flac"),
        "h.m4a": (["-c:a", "alac"], ".flac", "flac"),                        # lossless: FLAC, smaller
    }
    out = tmp_path / "cache"
    out.mkdir()
    for name, (codec, ext, kept_codec) in sources.items():
        src = tmp_path / name
        FFMPEG.run(["-y", *sine, *codec, str(src)])
        meta = FFMPEG.store(src, out / f"{src.stem}.flac", 5.0)
        kept = out / f"{src.stem}{ext}"
        assert [p.name for p in out.glob(f"{src.stem}.*")] == [kept.name], name
        info = FFMPEG.probe(kept)
        assert info["codec"] == kept_codec and info["duration"] == pytest.approx(5.0, abs=0.1), name
        assert meta and "lufs" in meta, name
        if ext != ".flac":
            assert sound_hash(kept) == sound_hash(src), name  # the very same sound, not made again
        else:
            assert "44100 Hz" in probe_text(kept) and "s16" in probe_text(kept), name  # CD quality, no more

    # A video's sound, without the video.
    video = tmp_path / "clip.mp4"
    FFMPEG.run(["-y", "-f", "lavfi", "-i", "testsrc=size=64x48:rate=10:duration=5", *sine,
                "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(video)])
    FFMPEG.store(video, out / "clip.flac", 5.0)
    assert "Video:" not in probe_text(out / "clip.m4a") and FFMPEG.probe(out / "clip.m4a")["codec"] == "aac"
    assert not list(out.glob("*.part"))


@needs_ffmpeg
@posix_only
def test_a_download_is_kept_the_way_youtube_sent_it(tmp_path):
    source = tmp_path / "song.webm"
    FFMPEG.synth(source, "x", 6, opus=True)
    exe = fake_tool(tmp_path, "yt-dlp", f"""
        import shutil, sys
        out = sys.argv[sys.argv.index("-o") + 1].replace("%(ext)s", "webm")
        print("BURNIT", 1000000, 1000000, "NA", flush=True)
        shutil.copy({str(source)!r}, out)
    """)
    yt = YtDlp(FakeTools(tmp_path, exe), FFMPEG, tmp_path / "work")
    meta = yt.download(TrackInfo("https://youtu.be/abc", "T", "A", 6.0, "abc"), tmp_path / "abc.flac",
                       lambda f: None, threading.Event())
    kept = tmp_path / "abc.webm"
    assert kept.is_file() and not (tmp_path / "abc.flac").exists() and meta and "lufs" in meta
    assert sound_hash(kept) == sound_hash(source)
    assert kept.stat().st_size < 200_000  # an Opus file's size, not FLAC's (about 1 MB for 6 s)


@posix_only
def test_a_failed_download_explains_itself(tmp_path):
    exe = fake_tool(tmp_path, "yt-dlp", """
        import sys
        print("ERROR: [youtube] abc: Private video. Sign in if you've been granted access", file=sys.stderr)
        sys.exit(1)
    """)
    yt = YtDlp(FakeTools(tmp_path, exe), FFMPEG, tmp_path / "work")
    with pytest.raises(EngineError) as e:
        yt.download(TrackInfo("https://youtu.be/abc", "T", "A", 6.0, "abc"), tmp_path / "a.flac", lambda f: None,
                    threading.Event())
    assert e.value.kind == "private"


@posix_only
def test_resolving_and_searching_use_yt_dlp_json(tmp_path):
    exe = fake_tool(tmp_path, "yt-dlp", """
        import json, sys
        target = sys.argv[-1]
        if target.startswith("ytsearch"):
            print(json.dumps({"_type": "playlist", "entries": [
                {"id": "mv", "title": "Band - Song (Official Music Video)", "channel": "Band", "duration": 200},
                {"id": "ly", "title": "Band - Song (Lyrics)", "channel": "Lyric Land", "duration": 201}]}))
        elif "playlist" in target:
            print(json.dumps({"_type": "playlist", "entries": [
                {"id": "a", "title": "One", "channel": "X", "duration": 100},
                {"id": "b", "title": "[Deleted video]"},
                {"id": "c", "title": "Two", "channel": "X", "duration": 120}]}))
        else:
            assert "--no-playlist" in sys.argv
            print(json.dumps({"id": "v1", "title": "Band - Song", "channel": "BandVEVO", "duration": 200}))
    """)
    yt = YtDlp(FakeTools(tmp_path, exe), FFMPEG, tmp_path / "work")
    assert [i.key for i in yt.resolve("https://www.youtube.com/playlist?list=PL1")] == ["a", "c"]
    single = yt.resolve("https://www.youtube.com/watch?v=v1&list=RDv1")
    assert len(single) == 1 and single[0].artist == "Band"
    alt = yt.find_alternative("Song", "Band", 200, {"v1"})
    assert alt.key == "ly" and alt.title == "Song"


# ---------------------------------------------------------------------- tools

def test_checksums_and_assets():
    sums = "abc123  other\n" + "a" * 64 + "  yt-dlp_linux\n" + "b" * 64 + "  yt-dlp.exe\n"
    assert expected_sum(sums, "yt-dlp_linux") == "a" * 64
    assert expected_sum(sums, "yt-dlp.exe") == "b" * 64
    assert expected_sum(("C" * 64) + "  deno-x.zip\r\n", "deno-x.zip") == "c" * 64
    assert expected_sum("nothing here", "x") is None
    windows = ("\r\nAlgorithm : SHA256\r\nHash      : " + "D" * 64 +
               "\r\nPath      : C:\\a\\deno\\deno\\target\\release\\deno-x86_64-pc-windows-msvc.zip\r\n\r\n")
    assert expected_sum(windows, "deno-x86_64-pc-windows-msvc.zip") == "d" * 64  # how Deno publishes it for Windows
    assert version_tuple("deno 2.6.5 (stable, release, x86_64)") == (2, 6, 5)
    assert ytdlp_asset() and deno_asset()


# ---------------------------------------------------------------------- audio

def test_loudness_and_gain():
    text = "...\n[Parsed_ebur128_0 @ 0x1] Summary:\n\n  Integrated loudness:\n    I:         -19.0 LUFS\n" \
           "    Threshold: -29.0 LUFS\n\n  Sample peak:\n    Peak:       -9.9 dBFS\n"
    meta = parse_ebur128(text)
    assert meta == {"lufs": -19.0, "peak": -9.9}
    assert gain_for(meta) == 5.0                              # up to -14 LUFS
    assert gain_for({"lufs": -10.0, "peak": -0.2}) == -4.0     # loud tracks come down
    assert gain_for({"lufs": -20.0, "peak": -2.0}) == 1.0      # but never clip
    assert gain_for(None) == 0.0
    assert parse_duration("  Duration: 00:03:41.93, start: 0") == pytest.approx(221.93)


@needs_ffmpeg
def test_cd_audio_formats(tmp_path):
    src = tmp_path / "a.flac"
    FFMPEG.synth(src, "fmt", 5)
    for fmt in ("wav", "aiff", "raw"):
        FFMPEG.to_cd_audio(src, tmp_path / f"a.{fmt}", fmt, 2.0)
    assert (tmp_path / "a.raw").stat().st_size % 2352 == 0
    assert (tmp_path / "a.raw").stat().st_size == pytest.approx(5 * 44100 * 4, abs=2352)
    assert macos.aiff_duration(tmp_path / "a.aiff") == pytest.approx(5.0, abs=0.01)
    FFMPEG.to_mp3(src, tmp_path / "a.mp3", "Title", "Artist", 1, "Album")
    assert FFMPEG.duration(tmp_path / "a.mp3") == pytest.approx(5.0, abs=0.1)
    FFMPEG.synth(tmp_path / "blip.flac", "blip", 1)
    FFMPEG.to_cd_audio(tmp_path / "blip.flac", tmp_path / "blip.aiff", "aiff")
    assert macos.aiff_duration(tmp_path / "blip.aiff") == pytest.approx(4.0, abs=0.01)  # a CD track's least


# ---------------------------------------------------------------------- Linux burning

def test_wodim_progress_and_cdparanoia_table():
    assert linux.parse_progress("Track 03:   12 of   40 MB written (fifo 100%) [buf  98%]  16.1x.") == (3, 0.3)
    assert linux.parse_progress("Fixating...") is None
    toc = """
Table of contents (audio tracks only):
track        length               begin        copy pre ch
===========================================================
  1.    16503 [03:40.03]        0 [00:00.00]    no   no  2
  2.    20250 [04:30.00]    16503 [03:40.03]    no   no  2
TOTAL   36753 [08:10.03]    (audio only)
"""
    tracks = linux.parse_toc(toc)
    assert [(t.number, round(t.duration, 2)) for t in tracks] == [(1, 220.04), (2, 270.0)]
    assert overall([100, 300], 1, 0.5) == pytest.approx(250 / 400)


@posix_only
def test_linux_burner_runs_wodim_and_reports_progress(tmp_path, monkeypatch):
    log = tmp_path / "args.txt"
    exe = fake_tool(tmp_path, "wodim", f"""
        import sys, time
        open({str(log)!r}, "w").write(" ".join(sys.argv[1:]))
        for track, size in ((1, 10), (2, 30)):
            for done in range(0, size + 1, 5):
                sys.stdout.write(f"Track {{track:02d}}: {{done:4d}} of {{size:4d}} MB written (fifo 100%)\\r")
                sys.stdout.flush()
                time.sleep(0.01)
            print()
        print("Fixating...")
    """)
    monkeypatch.setattr(linux, "burn_tool", lambda: str(exe))
    items = [BurnItem("t1", 100, tmp_path / "01.wav"), BurnItem("t2", 300, tmp_path / "02.wav")]
    seen = []
    linux.LinuxBurner().burn("/dev/sr0", items, "audio", "16", True, True, "Mix", seen.append, threading.Event())
    args = log.read_text()
    assert "dev=/dev/sr0" in args and "speed=16" in args and "-audio" in args and "-eject" in args
    assert args.endswith("01.wav " + str(tmp_path / "02.wav"))
    assert seen == sorted(seen) and seen[-1] == 1.0
    assert any(0.2 < s < 0.3 for s in seen)  # track 1 done = 100 of 400 seconds


def wav(path: Path, frames: int) -> Path:
    import wave

    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(bytes(frames * 4))
    return path


@posix_only
def test_linux_writes_song_names_as_cd_text(tmp_path, monkeypatch):
    log = tmp_path / "args.txt"
    exe = fake_tool(tmp_path, "wodim", f"""
        import sys
        open({str(log)!r}, "w").write(" ".join(sys.argv[1:]))
        print("Fixating...")
    """)
    monkeypatch.setattr(linux, "burn_tool", lambda: str(exe))
    assert linux.LinuxBurner().cd_text() == (True, "")
    items = [BurnItem("t1", 4, wav(tmp_path / "01.wav", 588 * 300 + 10), "Don’t Stop", "Ada"),
             BurnItem("t2", 4, wav(tmp_path / "02.wav", 588 * 400), "Café", "Bo")]
    linux.LinuxBurner().burn("/dev/sr0", items, "audio", "16", True, False, "Road trip", lambda f: None,
                             threading.Event(), cd_text=True)
    args = log.read_text()
    assert "-dao -useinfo -text -pad -audio" in args  # CD-Text is written disc-at-once
    first = (tmp_path / "01.inf").read_bytes().decode("latin-1").splitlines()
    assert "Albumtitle=\t'Road trip'" in first and "Albumperformer=\t'Various Artists'" in first
    assert "Tracktitle=\t'Don't Stop'" in first and "Performer=\t'Ada'" in first
    assert "Tracklength=\t300, 10" in first  # 588 frames are a sector
    second = (tmp_path / "02.inf").read_bytes().decode("latin-1").splitlines()
    assert "Tracktitle=\t'Café'" in second and "Tracknumber=\t2" in second and "Tracklength=\t400, 0" in second

    # Without it (or on an MP3 CD) the burn is track-at-once, as before, with no .inf files.
    for f in tmp_path.glob("*.inf"):
        f.unlink()
    linux.LinuxBurner().burn("/dev/sr0", items, "audio", "16", True, False, "Road trip", lambda f: None,
                             threading.Event())
    assert "-dao" not in log.read_text() and not list(tmp_path.glob("*.inf"))


def test_where_cd_text_cant_be_written_the_burner_says_why(tmp_path, monkeypatch):
    real = tmp_path / "cdrskin"
    real.write_text("")
    link = tmp_path / "cdrecord"
    link.symlink_to(real)
    monkeypatch.setattr(linux, "burn_tool", lambda: str(link))
    able, why = linux.LinuxBurner().cd_text()
    assert not able and "wodim" in why  # Fedora's cdrecord is cdrskin, which doesn't read .inf files
    monkeypatch.setattr(linux, "burn_tool", lambda: None)
    assert not linux.LinuxBurner().cd_text()[0]
    assert macos.MacBurner().cd_text()[0] is False and "drutil" in macos.MacBurner().cd_text()[1]
    assert win.WindowsBurner().cd_text()[0] is False and "IMAPI2" in win.WindowsBurner().cd_text()[1]


@posix_only
def test_cancelling_a_linux_burn_stops_the_tool(tmp_path, monkeypatch):
    exe = fake_tool(tmp_path, "wodim", """
        import time
        for i in range(400):
            print(f"Track 01: {i:4d} of  400 MB written", flush=True)
            time.sleep(0.02)
    """)
    monkeypatch.setattr(linux, "burn_tool", lambda: str(exe))
    cancel = threading.Event()
    threading.Timer(0.2, cancel.set).start()
    with pytest.raises(Cancelled):
        linux.LinuxBurner().burn("/dev/sr0", [BurnItem("t", 60, tmp_path / "a.wav")], "audio", "max", True,
                                 False, "x", lambda f: None, cancel)


@posix_only
def test_a_failing_burn_tool_becomes_a_burn_error(tmp_path, monkeypatch):
    exe = fake_tool(tmp_path, "wodim", """
        import sys
        print("wodim: Input/output error. write_g1: scsi sendcmd: no error")
        print("wodim: A write error occurred.")
        sys.exit(255)
    """)
    monkeypatch.setattr(linux, "burn_tool", lambda: str(exe))
    lines = []
    with pytest.raises(EngineError) as e:
        linux.LinuxBurner().burn("/dev/sr0", [BurnItem("t", 60, tmp_path / "a.wav")], "audio", "8", True, False,
                                 "x", lambda f: None, threading.Event(), log=lines.append)
    assert e.value.kind == "burn" and "write error" in e.value.message
    # The burn log gets the command, everything the tool said, and how it ended.
    assert lines[0].startswith("$ ") and "dev=/dev/sr0" in lines[0] and "speed=8" in lines[0]
    assert lines[1:] == ["wodim: Input/output error. write_g1: scsi sendcmd: no error", "wodim: A write error occurred.",
                         "(it ended with exit code 255)"]


def test_windows_progress_goes_in_the_log_about_once_a_second():
    from burnit.engines.burners import windows

    class Event:  # what IMAPI2's track-at-once Update event carries
        CurrentAction, CurrentTrackNumber, StartLba, SectorCount = 2, 1, 0, 30000
        UsedSystemBuffer, TotalSystemBuffer = 7, 8

        def __init__(self, last):
            self.LastWrittenLba = last

    lines = []
    progress = windows.Progress([60.0], lambda f: None, threading.Event(), lines.append, windows.TAO_ACTIONS)
    progress.note(Event(0), now=100.0)
    progress.note(Event(600), now=100.5)    # too soon: not logged
    progress.note(Event(1200), now=101.0)   # 1200 sectors in a second: 16x
    assert lines == ["IMAPI2: writing, track 1, sector 0 of 30000, buffer 87% full",
                     "IMAPI2: writing, track 1, sector 1200 of 30000, about 16.0x, buffer 87% full"]


def test_burn_logs_keep_the_newest_twenty_and_leave_out_the_home_folder(tmp_path):
    import os

    from burnit.burnlog import BurnLog

    folder = tmp_path / "logs"
    folder.mkdir()
    for i in range(25):
        old = folder / f"burn-2026-01-{i + 1:02d}-120000.log"
        old.write_text("old")
        os.utime(old, (1_000_000 + i, 1_000_000 + i))
    log = BurnLog(folder)
    log.step("Burning")
    log.tool(f"$ wodim -audio {Path.home() / 'Library' / '01.wav'}")
    logs = sorted(folder.glob("burn-*.log"))
    assert len(logs) == 20 and log.path in logs
    assert not (folder / "burn-2026-01-05-120000.log").exists() and (folder / "burn-2026-01-25-120000.log").exists()
    text = log.path.read_text()
    assert "== Burning" in text and "$ wodim -audio ~" in text and str(Path.home()) not in text
    assert log.text() == text


ATIP_BLANK = """
Device type    : Removable CD-ROM
ATIP info from disk:
  Indicated writing power: 5
  Is not unrestricted
  Is not erasable
  Disk sub type: Medium Type A, low Beta category (A-) (2)
  ATIP start of lead in:  -11849 (97:24/01)
  ATIP start of lead out: 359847 (79:59/72)
Disk type:    Long strategy type (Cyanine, AZO or similar)
Manuf. index: 11
Manufacturer: Taiyo Yuden Company Limited
"""


def test_reading_who_made_a_blank_disc():
    assert linux.parse_atip(ATIP_BLANK) == {"erasable": False, "maker": "Taiyo Yuden Company Limited",
                                            "seconds": 359847 / 75}  # 79:57.96, a little under 80 minutes
    rw = ATIP_BLANK.replace("Is not erasable", "Is erasable").replace("Taiyo Yuden Company Limited", "Unknown")
    rw = rw.replace("359847 (79:59/72)", "449849 (99:59/74)")  # a 100-minute disc
    assert linux.parse_atip(rw) == {"erasable": True, "seconds": 449849 / 75}
    assert linux.parse_atip("wodim: No disk / Wrong disk!") == {"erasable": False}


@posix_only
def test_linux_asks_wodim_about_each_disc_once(tmp_path, monkeypatch):
    calls = tmp_path / "calls.txt"
    exe = fake_tool(tmp_path, "wodim", f"""
        open({str(calls)!r}, "a").write("atip\\n")
        print({ATIP_BLANK!r})
    """)
    state = {"media": "blank"}
    monkeypatch.setattr(linux, "burn_tool", lambda: str(exe))
    monkeypatch.setattr(linux, "device_paths", lambda: ["/dev/sr0"])
    monkeypatch.setattr(linux, "can_write", lambda dev: True)
    monkeypatch.setattr(linux, "drive_name", lambda dev: "HL-DT-ST DVDRAM")
    monkeypatch.setattr(linux, "media_state", lambda dev: state["media"])
    burner = linux.LinuxBurner()
    for _ in range(3):
        drive = burner.drives()[0]
    assert drive.maker == "Taiyo Yuden Company Limited" and drive.name == "HL-DT-ST DVDRAM (sr0)"
    assert drive.capacity == 359847 / 75
    assert calls.read_text().count("atip") == 1  # it spins the disc up, so once per disc
    state["media"] = "none"
    assert burner.drives()[0].maker == ""
    state["media"] = "blank"  # another disc went in
    burner.drives()
    assert calls.read_text().count("atip") == 2


# ---------------------------------------------------------------------- macOS burning

DRUTIL_LIST = """   Vendor   Product           Rev   Bus       SupportLevel
1  HL-DT-ST DVDRW  GX40N      RQ00  USB       Unsupported
"""
STATUS_BLANK = """ Vendor   Product           Rev
 HL-DT-ST DVDRW  GX40N      RQ00

           Type: CD-R                 Name: /dev/disk4
       Sessions: 0                  Tracks: 0
   Overwritable:   00:00:00         blocks:        0 /   0.00MB /   0.00MiB
     Space Free:   79:59:72         blocks:   359847 / 736.97MB / 702.83MiB
    Writability: appendable, blank, overwritable
"""
STATUS_RW = STATUS_BLANK.replace("CD-R ", "CD-RW").replace("appendable, blank, overwritable", "appendable, erasable")


def test_drutil_listing_and_status():
    assert macos.parse_list(DRUTIL_LIST) == [("1", "HL-DT-ST DVDRW GX40N")]
    assert macos.parse_status(STATUS_BLANK) == {"media": "blank", "rewritable": False, "device": "/dev/disk4",
                                                "type": "CD-R", "seconds": 359847 / 75}
    used = macos.parse_status(STATUS_RW)
    assert used["media"] == "used" and used["rewritable"]
    assert macos.parse_status(" Vendor Product\n No Media Inserted\n")["media"] == "none"
    assert macos.parse_status(STATUS_BLANK.replace("CD-R ", "DVD-R"))["media"] == "wrong"


def test_mac_audio_cd_files(tmp_path):
    for name in ("1 Audio Track.aiff", "2 Our Song.aiff", "10 Audio Track.aiff", ".DS_Store", "notes.txt"):
        (tmp_path / name).write_bytes(b"")
    found = macos.track_files(tmp_path)
    assert [(n, title) for n, _p, title in found] == [(1, ""), (2, "Our Song"), (10, "")]


@posix_only
def test_mac_burner_runs_drutil(tmp_path, monkeypatch):
    log = tmp_path / "args.txt"
    exe = fake_tool(tmp_path, "drutil", f"""
        import sys, time
        open({str(log)!r}, "w").write(" ".join(sys.argv[1:]))
        for p in (0, 10, 50, 100):
            sys.stdout.write(f"Writing track 1: [####      ] {{p}}%\\r"); sys.stdout.flush(); time.sleep(0.01)
        print(); print("Closing..."); print("Burn completed.")
    """)
    monkeypatch.setattr(macos, "drutil", lambda: str(exe))
    folder = tmp_path / "disc"
    folder.mkdir()
    seen = []
    macos.MacBurner().burn("1", [BurnItem("t", 60, folder / "01.aiff")], "audio", "max", False, True, "Mix",
                           seen.append, threading.Event())
    args = log.read_text()
    assert args.startswith("-drive 1 burn -audio -noverify") and args.endswith(str(folder))
    assert "-speed" not in args and seen[-1] == 1.0



@posix_only
def test_a_disc_image_is_burned_as_it_is(tmp_path, monkeypatch):
    log = tmp_path / "args.txt"
    for name in ("wodim", "drutil"):
        fake_tool(tmp_path, name, f"""
            import sys
            open({str(log)!r}, "w").write(" ".join(sys.argv[1:]))
            print("Fixating...")
        """)
    monkeypatch.setattr(linux, "burn_tool", lambda: str(tmp_path / "wodim"))
    monkeypatch.setattr(linux, "iso_tool", lambda: None)  # no genisoimage: an image doesn't need it
    monkeypatch.setattr(macos, "drutil", lambda: str(tmp_path / "drutil"))
    iso = tmp_path / "Installer.iso"
    items = [BurnItem("image", 60, iso, title="Installer.iso")]
    seen = []
    linux.LinuxBurner().burn("/dev/sr0", items, "iso", "16", True, False, "Installer.iso", seen.append, threading.Event())
    args = log.read_text()
    assert args.endswith(f"-data {iso}") and "-audio" not in args and seen[-1] == 1.0
    macos.MacBurner().burn("1", items, "iso", "8", True, True, "Installer.iso", seen.append, threading.Event())
    args = log.read_text()
    assert args == f"-drive 1 burn -speed 8 {iso}"  # drutil burns an image file as it is, and checks it


# ---------------------------------------------------------------------- checking a disc after burning

def test_comparing_what_reads_back_with_what_was_burned():
    from burnit.engines import DiscTrack
    from burnit.engines.burners import compare_files, compare_tracks, spots, where

    found = [DiscTrack(1, 62.0), DiscTrack(2, 30.5)]  # each runs on into the 2-second gap after it
    assert compare_tracks(found, [60.0, 30.4]) is None
    assert compare_tracks(found, [60.0]) == "The disc has 2 tracks on it, but 1 were burned."
    assert compare_tracks(found, [60.0, 40.0]) == "Track 2 reads back as 0:30 long, but 0:40 was burned."
    assert compare_tracks(found, [55.0, 30.0]).startswith("Track 1 reads back as 1:02")

    on_disc = {"01 ONE.MP3": 1000, "02 two.mp3": 2000}
    assert compare_files(on_disc, [("01 One.mp3", 1000), ("02 two.mp3", 2000)]) is None  # names in any case
    assert compare_files(on_disc, [("03 three.mp3", 10)]) == "“03 three.mp3” isn’t on the disc."
    assert "wrong size (2,000 bytes, not 2,001)" in compare_files(on_disc, [("02 two.mp3", 2001)])

    assert spots(60.0) == [0.0, 29.0, 57.5]
    assert spots(1.0) == [0.0]  # a tiny track is read once
    assert [where(at, 60.0) for at in spots(60.0)] == ["at its start", "in the middle", "near its end"]
    assert linux.cd_time(0) == "0:00.00" and linux.cd_time(75.5) == "1:15.37"


def test_isoinfo_listing_gives_the_files_at_the_top_of_the_disc():
    text = """
Directory listing of /
d---------   0    0    0            2048 Dec 12 2026 [     23 02]  .
d---------   0    0    0            2048 Dec 12 2026 [     23 02]  ..
----------   0    0    0         4180032 Dec 12 2026 [     24 00]  01 First Song.mp3;1
----------   0    0    0          512000 Dec 12 2026 [   2066 00]  02 Second.mp3

Directory listing of /extra/
----------   0    0    0             100 Dec 12 2026 [   3000 00]  hidden.mp3
"""
    assert linux.parse_isoinfo(text) == {"01 First Song.mp3": 4180032, "02 Second.mp3": 512000}


CDPARANOIA = r"""
    import os, pathlib, sys
    args = sys.argv[1:]
    with open(os.environ["CALLS"], "a") as f:
        f.write(" ".join(args) + "\n")
    if "-Q" in args:
        sys.stderr.write(
            "Table of contents (audio tracks only):\n"
            "track        length               begin        copy pre ch\n"
            "===========================================================\n"
            "  1.     4650 [01:02.00]        0 [00:00.00]    no   no  2\n"
            "  2.     2288 [00:30.38]     4650 [01:02.00]    no   no  2\n"
            "TOTAL    6938 [01:32.38]    (audio only)\n")
        sys.exit(0)
    span, out = args[-2], args[-1]
    if os.environ.get("BAD_SPAN") and span.startswith(os.environ["BAD_SPAN"]):
        print("scsi_read error: sector=12345", file=sys.stderr)
        sys.exit(1)
    pathlib.Path(out).write_bytes(bytes(44 + 2352 * 150))
"""


@posix_only
def test_linux_check_reads_the_track_list_then_a_little_of_every_track(tmp_path, monkeypatch):
    fake_tool(tmp_path, "cdparanoia", CDPARANOIA)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CALLS", str(tmp_path / "calls.txt"))
    lines = []
    linux.LinuxReader().check("/dev/sr0", [60.0, 30.4], [], "audio", threading.Event(), log=lines.append)
    calls = (tmp_path / "calls.txt").read_text().splitlines()
    assert calls[0] == "-Q -d /dev/sr0"
    reads = [c.split()[-2] for c in calls[1:]]
    assert reads[:3] == ["1[0:00.00]-1[0:02.00]", "1[0:30.00]-1[0:32.00]", "1[0:59.37]-1[1:01.37]"]
    assert len(reads) == 6 and reads[3].startswith("2[0:00.00]")
    assert "Read back: track 1 1:02, track 2 0:31" in lines

    with pytest.raises(EngineError) as e:  # a track that was burned short
        linux.LinuxReader().check("/dev/sr0", [60.0, 40.0], [], "audio", threading.Event())
    assert e.value.kind == "verify" and "Track 2 reads back as 0:31 long" in e.value.message

    monkeypatch.setenv("BAD_SPAN", "2[0:14")  # the middle of track 2 won't read
    with pytest.raises(EngineError) as e:
        linux.LinuxReader().check("/dev/sr0", [60.0, 30.4], [], "audio", threading.Event())
    assert (e.value.kind, e.value.message) == ("verify", "Track 2 wouldn’t read back in the middle.")


@posix_only
def test_linux_check_says_plainly_when_it_cant_check(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))  # no cdparanoia, no isoinfo
    with pytest.raises(EngineError) as e:
        linux.LinuxReader().check("/dev/sr0", [60.0], [], "audio", threading.Event())
    assert e.value.kind == "unchecked" and "cdparanoia" in e.value.message
    monkeypatch.setattr(linux.Path, "read_text", lambda self, *a, **k: "")  # nothing mounted
    with pytest.raises(EngineError) as e:
        linux.LinuxReader().check("/dev/sr0", [], [("01 a.mp3", 10)], "mp3", threading.Event())
    assert e.value.kind == "unchecked" and "isoinfo" in e.value.message


@posix_only
def test_linux_check_of_an_mp3_disc_lists_its_files(tmp_path, monkeypatch):
    fake_tool(tmp_path, "isoinfo", """
        print("Directory listing of /")
        print("----------   0    0    0            1000 Dec 12 2026 [     24 00]  01 One.mp3;1")
        print("----------   0    0    0            2000 Dec 12 2026 [     25 00]  02 Two.mp3;1")
    """)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(linux.Path, "read_text", lambda self, *a, **k: "")  # nothing mounted
    lines = []
    linux.LinuxReader().check("/dev/sr0", [], [("01 One.mp3", 1000), ("02 Two.mp3", 2000)], "mp3",
                              threading.Event(), log=lines.append)
    assert lines == ["Read back with isoinfo: 2 files"]
    with pytest.raises(EngineError) as e:
        linux.LinuxReader().check("/dev/sr0", [], [("01 One.mp3", 1000), ("03 Three.mp3", 5)], "mp3",
                                  threading.Event())
    assert (e.value.kind, e.value.message) == ("verify", "“03 Three.mp3” isn’t on the disc.")


def test_windows_check_reads_the_table_of_contents_then_raw_sectors(monkeypatch):
    closed, reads = [], []
    monkeypatch.setattr(ctypes, "windll", type("W", (), {"kernel32": type("K", (), {
        "CloseHandle": staticmethod(lambda h: closed.append(h.value))})})(), raising=False)
    reader = win.WindowsReader()
    monkeypatch.setattr(reader, "_open", lambda drive_id: 7)
    monkeypatch.setattr(reader, "_toc", lambda handle: None)
    monkeypatch.setattr(win, "toc_tracks", lambda toc: [(1, 0, 4650), (2, 4650, 2288)])
    bad = set()
    monkeypatch.setattr(reader, "_raw", lambda handle, first, count, buf: reads.append((first, count)) or first not in bad)
    reader.check("E:", [60.0, 30.4], [], "audio", threading.Event())
    assert reads[:3] == [(0, 150), (30 * 75, 150), (int(59.5 * 75), 150)] and len(reads) == 6
    assert closed == [7]

    bad.add(4650 + int(14.25 * 75))  # the middle of track 2
    with pytest.raises(EngineError) as e:
        reader.check("E:", [60.0, 30.4], [], "audio", threading.Event())
    assert (e.value.kind, e.value.message) == ("verify", "Track 2 wouldn’t read back in the middle.")


@posix_only
def test_a_mac_disc_that_burns_but_fails_drutils_check(tmp_path, monkeypatch):
    exe = fake_tool(tmp_path, "drutil", """
        import sys
        print("Writing track 1: 100%"); print("Verifying..."); print("Burn failed: Verification failed."); sys.exit(1)
    """)
    monkeypatch.setattr(macos, "drutil", lambda: str(exe))
    with pytest.raises(EngineError) as e:
        macos.MacBurner().burn("1", [BurnItem("t", 60, tmp_path / "01.aiff")], "audio", "8", True, True, "Mix",
                               lambda f: None, threading.Event())
    assert e.value.kind == "verify" and e.value.message.startswith("drutil couldn’t read it back")


def test_a_mac_checks_while_it_burns_so_the_reader_doesnt():
    assert macos.MacBurner.verifies_itself and not linux.LinuxBurner.verifies_itself
    assert not win.WindowsBurner.verifies_itself
    with pytest.raises(EngineError) as e:
        macos.MacReader().check("1", [60.0], [], "audio", threading.Event())
    assert e.value.kind == "unchecked"


# ---------------------------------------------------------------------- Windows reading (the parts that aren't COM)

def test_windows_reads_how_much_a_blank_disc_holds(monkeypatch):
    class Format:
        CurrentPhysicalMediaType = win.CDR
        MediaHeuristicallyBlank = True
        FreeSectorsOnMedia = 404850  # a 90-minute CD-R

        def IsRecorderSupported(self, rec):
            return True

    monkeypatch.setattr(win, "dispatch", lambda name: Format())
    assert win.media_of(object()) == ("blank", False, 5398.0)
    Format.MediaHeuristicallyBlank = False
    assert win.media_of(object()) == ("used", False, None)


def test_windows_table_of_contents():
    toc = win.CDROM_TOC()
    toc.FirstTrack, toc.LastTrack = 1, 3

    def entry(i, number, minute, second, frame, data=False):
        t = toc.TrackData[i]
        t.TrackNumber, t.ControlAdr = number, 0x14 if data else 0x10
        t.Address[1], t.Address[2], t.Address[3] = minute, second, frame

    entry(0, 1, 0, 2, 0)        # starts at sector 0 (00:02:00 including the 2-second lead-in)
    entry(1, 2, 3, 42, 3)
    entry(2, 3, 8, 12, 3, True)  # a data track: skipped
    entry(3, 0xAA, 9, 0, 0)      # lead-out
    tracks = win.toc_tracks(toc)
    # An Enhanced CD: the last song stops short of the data session by the gap between sessions.
    assert tracks == [(1, 0, 16503), (2, 16503, 20250 - win.SESSION_GAP)]
    assert win.wav_header(4)[:4] == b"RIFF" and len(win.wav_header(4)) == 44
    assert ctypes.sizeof(win.CDROM_TOC) == 804


def test_reading_a_music_files_tags():
    text = """Input #0, mov,mp4,m4a,3gp,3g2,mj2, from '/x/03 Song.m4a':
  Metadata:
    major_brand     : M4A
    title           : Song Title
    album_artist    : The Band
  Duration: 00:03:21.50, start: 0.000000, bitrate: 256 kb/s
    Chapter #0:0: start 0.000000, end 60.000000
      Metadata:
        title           : Chapter One
  Stream #0:0[0x1](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, stereo
    Metadata:
      title           : Stream title
"""
    assert parse_probe(text) == {"duration": 201.5, "title": "Song Title", "artist": "The Band", "audio": True,
                                 "codec": "aac", "picture": -1}
    with_art = parse_probe(text + "  Stream #0:1[0x0]: Video: mjpeg (Baseline), yuvj444p(pc), 500x500, 90k tbn (attached pic)\n")
    assert with_art["picture"] == 0  # the song's own artwork: the first picture
    video = text + "  Stream #0:1: Video: h264 (High), yuv420p, 1920x1080, 25 fps\n"
    assert parse_probe(video)["picture"] == -1  # a music video's frames aren't artwork
    both = video + "  Stream #0:2: Video: png, rgb24(pc), 600x600, 90k tbn (attached pic)\n"
    assert parse_probe(both)["picture"] == 1
    untagged = parse_probe(text.replace("    title           : Song Title\n", ""))
    assert untagged["title"] == ""  # never a chapter's or a stream's
    assert not parse_probe("/x/notes.txt: Invalid data found when processing input")["audio"]
    named = parse_probe(text.replace("/x/03 Song.m4a", "/x/Mix Duration: 01:00:00 Stream #0:1: Audio: x.m4a"))
    assert named["duration"] == 201.5 and named["title"] == "Song Title"  # the file's name isn't the report
    assert named["codec"] == "aac"
    ogg = parse_probe("""Input #0, ogg, from 'x.opus':
  Duration: 00:00:02.01, start: 0.000000, bitrate: 72 kb/s
  Stream #0:0: Audio: opus, 48000 Hz, mono, fltp
    Metadata:
      encoder         : Lavc63.1.100 libopus
      title           : Opus Song
      artist          : Opus Band
""")
    assert (ogg["title"], ogg["artist"]) == ("Opus Song", "Opus Band")  # Ogg keeps its tags with the stream
    assert ogg["codec"] == "opus"


def test_only_paths_the_system_dropped_are_believed():
    from burnit.drops import NativeDrops, dropped_paths

    drops = NativeDrops()
    drops += [("a b.mp3", "/Users/x/a%20b.mp3"), ("Album", "/Users/x/Album")]  # as pywebview's platform code adds them
    event = {"type": "drop", "dataTransfer": {"files": [
        {"name": "a b.mp3", "pywebviewFullPath": "/Users/x/a b.mp3"},
        {"name": "forged", "pywebviewFullPath": "/Users"},  # put there by the page itself
        {"name": "from a web page"},
    ]}}
    assert dropped_paths(event, drops) == (["/Users/x/a b.mp3"], 2)
    assert dropped_paths(event, drops) == ([], 3)  # each drop is believed once
    assert dropped_paths({"dataTransfer": None}, drops) == ([], 0)


def test_only_one_burnit_runs_per_data_folder(tmp_path):
    from burnit.instance import InstanceLock

    first, second = InstanceLock(tmp_path), InstanceLock(tmp_path)
    assert first.acquire()
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


def test_picking_music_out_of_a_drop(tmp_path):
    from burnit.controller import file_key, music_files, title_from_file

    (tmp_path / "Album" / "CD2").mkdir(parents=True)
    for name in ("Album/2 b.mp3", "Album/10 c.mp3", "Album/CD2/1 d.flac", "Album/.hidden.mp3", "Album/cover.jpg",
                 "one.WAV", "readme.txt"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "link.wav").symlink_to(tmp_path / "one.WAV")
    picked = music_files([str(tmp_path / "one.WAV"), str(tmp_path / "Album"), str(tmp_path / "readme.txt"),
                          str(tmp_path / "one.WAV"), str(tmp_path / "link.wav"), "not/absolute.mp3",
                          str(tmp_path / "gone.mp3")])
    assert [p.relative_to(tmp_path).as_posix() for p in picked.found] == [
        "one.WAV", "Album/2 b.mp3", "Album/10 c.mp3", "Album/CD2/1 d.flac", "gone.mp3"]  # the same file once
    assert picked.skipped == ["readme.txt"] and not picked.too_big
    assert file_key(tmp_path / "link.wav") == file_key(tmp_path / "one.WAV")
    assert title_from_file(tmp_path / "01 - Intro.mp3") == "Intro"
    assert title_from_file(tmp_path / "07 Song_name.flac") == "Song name"
    assert title_from_file(tmp_path / "99 Problems.mp3") == "99 Problems"  # a number that's part of the name
    key = file_key(tmp_path / "one.WAV")
    assert key.startswith("f-") and key == file_key(tmp_path / "one.WAV")
    (tmp_path / "one.WAV").write_bytes(b"changed")
    import os
    os.utime(tmp_path / "one.WAV", ns=(1, 1))
    assert file_key(tmp_path / "one.WAV") != key  # a changed file is copied in again


def test_the_demo_reads_a_burned_disc_image_as_a_data_disc(tmp_path):
    from burnit.engines.demo import demo_engines
    from burnit.settings import Settings

    engines = demo_engines(Settings(tmp_path / "s.json"), FFMPEG, pace=0.01)
    engines.burner.close_tray("D:")
    engines.burner.burn("D:", [BurnItem("image", 60, tmp_path / "x.iso")], "iso", "16", False, False, "x.iso",
                        lambda f: None, threading.Event())
    with pytest.raises(EngineError, match="no music"):
        engines.reader.read("D:")


@pytest.mark.skipif(not Ffmpeg().available, reason="ffmpeg isn't available")
def test_a_youtube_songs_picture_is_its_thumbnail_cut_square(tmp_path, monkeypatch):
    from burnit.engines import ytdlp

    ffmpeg = Ffmpeg()
    asked = []

    def fetch(url, dest, timeout=60):
        asked.append(url)
        if "maxresdefault" in url:  # an older video has no HD thumbnail
            raise EngineError("network", "404")
        # 480x360: a 16:9 picture (red) in black bars
        ffmpeg.run(["-y", "-f", "lavfi", "-i", "color=c=black:s=480x360", "-vf",
                    "drawbox=x=0:y=45:w=480:h=270:color=red:t=fill", "-frames:v", "1", "-f", "image2", str(dest)])

    monkeypatch.setattr(ytdlp, "fetch", fetch)
    engine = ytdlp.YtDlp(tools=None, ffmpeg=ffmpeg, work_dir=tmp_path / "work")
    dest = tmp_path / "art" / "abcdefghijk.jpg"
    assert engine.artwork(TrackInfo("https://www.youtube.com/watch?v=abcdefghijk", "Song", "", 200), dest)
    assert asked == ["https://i.ytimg.com/vi/abcdefghijk/maxresdefault.jpg", "https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg"]
    corner = ffmpeg.output(["-i", str(dest), "-vf", "crop=8:8:0:0", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
    assert corner[0] > 120 and corner[1] < 40  # red to the corner: the black bars are cut off
    assert picture_size(ffmpeg, dest) == (720, 720)
    assert not list((tmp_path / "work").iterdir())  # nothing left behind
    asked.clear()
    assert not engine.artwork(TrackInfo("https://www.youtube.com/watch?v=../../x", "Song", "", 200), dest)
    assert asked == []  # not a video id: never asked for


def picture_size(ffmpeg, path):
    import re
    import subprocess

    text = subprocess.run([ffmpeg.exe, "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    width, height = re.search(r"Video: .*?, (\d+)x(\d+)", text).groups()
    return int(width), int(height)


def test_a_download_cut_short_is_never_taken_as_finished(tmp_path):
    import socket

    from burnit.engines import tools

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def serve():  # says 1000 bytes are coming, sends 300, then hangs up without a word
        conn, _ = listener.accept()
        conn.recv(4096)
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\nConnection: close\r\n\r\n" + b"x" * 300)
        conn.close()

    threading.Thread(target=serve, daemon=True).start()
    dest = tmp_path / "yt-dlp.new"
    with pytest.raises(EngineError, match="cut short"):
        tools.fetch(f"http://127.0.0.1:{listener.getsockname()[1]}/yt-dlp", dest, timeout=10)
    listener.close()
    assert list(tmp_path.iterdir()) == []


def test_setup_that_fails_unexpectedly_says_so_and_carries_on(tmp_path):
    from burnit.engines.tools import ToolManager

    manager = ToolManager(tmp_path / "tools")
    got = []

    def ytdlp(progress, status):
        raise PermissionError(13, "The file is in use")  # a virus scanner looking at the new program, say

    def deno(progress, status):
        got.append("deno")
        manager.deno.write_bytes(b"deno")

    manager._get_ytdlp, manager._get_deno = ytdlp, deno
    with pytest.raises(EngineError, match="Couldn’t set up yt-dlp"):
        manager.install(lambda items: None)
    status = {item["id"]: item["status"] for item in manager.status()}
    assert status["yt-dlp"] == "error" and got == ["deno"]  # the setup screen offers Try again, and Deno still came


def test_a_settings_file_held_open_for_a_moment_isnt_taken_for_a_damaged_one(tmp_path, monkeypatch):
    import builtins

    from burnit import storage

    path = tmp_path / "library.json"
    storage.write_json(path, {"discs": [1, 2]})
    tries = []

    def busy(*args, **kwargs):  # held by a backup program for the first two tries
        tries.append(1)
        if len(tries) <= 2:
            raise PermissionError(13, "in use")
        return builtins.open(*args, **kwargs)

    monkeypatch.setattr(storage, "open", busy, raising=False)
    monkeypatch.setattr(storage.time, "sleep", lambda s: None)
    assert storage.read_json(path, {}) == {"discs": [1, 2]} and path.exists()
    monkeypatch.undo()
    path.write_text("{ not json")
    assert storage.read_json(path, {"discs": []}) == {"discs": []}
    assert not path.exists() and (tmp_path / "library.json.bad").exists()  # damaged: set aside


@posix_only
def test_a_folder_that_cant_be_locked_still_lets_burnit_start(tmp_path, monkeypatch):
    import errno
    import fcntl

    from burnit.instance import InstanceLock

    def unsupported(fd, how):  # a network drive with no locks
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(fcntl, "flock", unsupported)
    assert InstanceLock(tmp_path).acquire()


def test_drops_reach_pywebview_or_just_stop(monkeypatch):
    from burnit.drops import install

    webview_dom = pytest.importorskip("webview.dom")
    before = webview_dom._dnd_state.get("paths")
    try:
        drops = install()
        webview_dom._dnd_state["paths"] += [("a.mp3", "/Users/x/a.mp3")]  # as pywebview adds what the system dropped
        assert drops.take("/Users/x/a.mp3")
    finally:
        webview_dom._dnd_state["paths"] = before
    monkeypatch.setitem(sys.modules, "webview.dom", None)  # a pywebview without it: BurnIT still starts
    assert not install().take("/Users/x/a.mp3")


def test_leftover_work_files_go_at_the_next_start(tmp_path):
    from burnit.cache import AudioCache

    cache = AudioCache(tmp_path)
    left = cache.work / "dl-abc" / "song.webm.part"
    left.parent.mkdir(parents=True)
    left.write_bytes(b"half a download")
    AudioCache(tmp_path)
    assert not cache.work.exists()


@posix_only
@pytest.mark.skipif(not Ffmpeg().available, reason="ffmpeg isn't available")
def test_ffmpeg_is_stopped_when_what_it_reads_never_comes(tmp_path):
    import time

    ffmpeg = Ffmpeg()
    os.mkfifo(tmp_path / "stuck.wav")  # like a file still coming down from the cloud
    start = time.monotonic()
    with pytest.raises(EngineError, match="stopped responding"):
        ffmpeg.run(["-y", "-i", str(tmp_path / "stuck.wav"), "-f", "null", "-"], timeout=1)
    assert time.monotonic() - start < 5
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    with pytest.raises(Cancelled):
        ffmpeg.run(["-y", "-i", str(tmp_path / "stuck.wav"), "-f", "null", "-"], cancel=cancel, timeout=60)
    assert time.monotonic() - start < 8


@pytest.mark.skipif(not Ffmpeg().available, reason="ffmpeg isn't available")
def test_a_thumbnail_cut_short_is_refused_rather_than_patched(tmp_path):
    ffmpeg = Ffmpeg()
    whole = tmp_path / "whole.jpg"
    ffmpeg.run(["-y", "-f", "lavfi", "-i", "testsrc=s=1280x720", "-frames:v", "1", str(whole)])
    cut = tmp_path / "cut.jpg"
    cut.write_bytes(whole.read_bytes()[: whole.stat().st_size * 6 // 10])
    with pytest.raises(EngineError):
        ffmpeg.square_picture(cut, tmp_path / "art.jpg", 720, letterboxed=True, whole=True)
    ffmpeg.square_picture(whole, tmp_path / "art.jpg", 720, letterboxed=True, whole=True)
    assert picture_size(ffmpeg, tmp_path / "art.jpg") == (720, 720)
