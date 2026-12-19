"""Where BurnIT keeps its files, and bringing the audio and tools over from where an older one kept them."""

import os
import shutil
import types
from pathlib import Path

import pytest

from burnit import paths
from burnit.audio import Ffmpeg

FFMPEG = Ffmpeg()


def tree(folder: Path) -> dict:
    """Every file under folder, as {relative path: bytes}."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def old_layout(data: Path) -> dict:
    """The audio and tools as an older BurnIT left them in its data folder. Returns what should move."""
    files = {
        "audio/abc123.flac": b"a song" * 1000,
        "audio/abc123.json": b'{"duration": 200}',
        "audio/art/abc123.jpg": b"\xff\xd8\xff a picture",
        "audio/f-9f8e7d.m4a": b"a song from a file" * 500,
        "tools/yt-dlp.exe": b"MZ yt-dlp",
        "tools/deno.exe": b"MZ deno",
        "tools/cache/youtube-nsig/x.json": b"{}",
    }
    for name, data_ in files.items():
        (data / name).parent.mkdir(parents=True, exist_ok=True)
        (data / name).write_bytes(data_)
    for name in ("audio/work/dl-abc/song.webm.part", "audio/play/abc123.wav", "audio/clips/abc123.wav"):
        (data / name).parent.mkdir(parents=True, exist_ok=True)
        (data / name).write_bytes(b"in between")  # made again when needed: never moved
    (data / "library.json").write_text("{}")
    (data / "covers").mkdir()
    (data / "covers" / "disc1.jpg").write_bytes(b"a cover")
    return files


def other_disk(monkeypatch, old: Path):
    """Moving anything out of old fails the way it does between two disks, so it's copied."""
    real_rename, real_replace = os.rename, os.replace

    def refuse(real):
        def move(src, dest, *args, **kwargs):
            if Path(src).resolve().is_relative_to(old.resolve()):
                raise OSError(18, "Invalid cross-device link")
            return real(src, dest, *args, **kwargs)
        return move

    monkeypatch.setattr(paths.os, "rename", refuse(real_rename))
    monkeypatch.setattr(paths.os, "replace", refuse(real_replace))


def test_on_windows_audio_and_tools_live_in_local_appdata(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.delenv("BURNIT_DATA_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    assert paths.data_dir() == tmp_path / "Roaming" / "BurnIT"
    assert paths.local_dir() == tmp_path / "Local" / "BurnIT" and paths.local_dir().is_dir()

    monkeypatch.setenv("BURNIT_DATA_DIR", str(tmp_path / "mine"))  # one folder for everything, as the tests use
    assert paths.data_dir() == paths.local_dir() == tmp_path / "mine"


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_elsewhere_everything_stays_in_one_folder(tmp_path, monkeypatch, platform):
    monkeypatch.setattr(paths, "sys", types.SimpleNamespace(platform=platform))
    monkeypatch.delenv("BURNIT_DATA_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setattr(paths.Path, "home", classmethod(lambda cls: tmp_path))
    assert paths.local_dir() == paths.data_dir()


def test_the_old_audio_and_tools_move_over_in_one_go(tmp_path):
    data, local = tmp_path / "Roaming", tmp_path / "Local"
    files = old_layout(data)
    paths.move_local_folders(data, local)
    assert tree(local) == files
    assert not (data / "audio").exists() and not (data / "tools").exists()
    assert tree(data) == {"library.json": b"{}", "covers/disc1.jpg": b"a cover"}  # the rest stays put
    paths.move_local_folders(data, local)  # every later start: nothing to do
    assert tree(local) == files


def test_across_disks_each_file_is_copied_then_let_go(tmp_path, monkeypatch):
    data, local = tmp_path / "Roaming", tmp_path / "Local"
    files = old_layout(data)
    other_disk(monkeypatch, data)
    assert paths.move_in(data / "audio", local / "audio", skip=paths.THROWAWAY)
    assert paths.move_in(data / "tools", local / "tools")
    assert tree(local) == files
    assert not (data / "audio").exists() and not (data / "tools").exists()
    assert not list(local.rglob("*.moving"))


def test_a_copy_stopped_halfway_loses_nothing_and_carries_on_next_time(tmp_path, monkeypatch):
    data, local = tmp_path / "Roaming", tmp_path / "Local"
    files = old_layout(data)
    other_disk(monkeypatch, data)
    real_copy, copied = shutil.copy2, []

    def full_disk(src, dest, *args, **kwargs):
        if len(copied) == 2:
            Path(dest).write_bytes(b"half")  # part written, then the disk is full
            raise OSError(28, "No space left on device")
        copied.append(src)
        return real_copy(src, dest, *args, **kwargs)

    monkeypatch.setattr(paths.shutil, "copy2", full_disk)
    assert not paths.move_in(data / "audio", local / "audio", skip=paths.THROWAWAY)
    moved, left = tree(local / "audio"), tree(data / "audio")
    assert len(moved) == 2 and moved.keys().isdisjoint(left.keys())  # each file in one place, whole
    assert {**moved, **left} == {k[len("audio/"):]: v for k, v in files.items() if k.startswith("audio/")}
    assert not list(local.rglob("*.moving"))

    monkeypatch.setattr(paths.shutil, "copy2", real_copy)  # room again, at the next start
    paths.move_local_folders(data, local)
    assert tree(local) == files and not (data / "audio").exists()


def test_what_the_new_folder_already_has_is_kept(tmp_path):
    data, local = tmp_path / "Roaming", tmp_path / "Local"
    old_layout(data)
    (local / "tools").mkdir(parents=True)
    (local / "tools" / "yt-dlp.exe").write_bytes(b"MZ a newer yt-dlp")  # fetched since, by the newer BurnIT
    paths.move_local_folders(data, local)
    assert (local / "tools" / "yt-dlp.exe").read_bytes() == b"MZ a newer yt-dlp"
    assert (local / "tools" / "deno.exe").read_bytes() == b"MZ deno"
    assert not (data / "tools").exists()


def test_a_file_that_cant_be_let_go_is_tried_again_next_time(tmp_path, monkeypatch):
    data, local = tmp_path / "Roaming", tmp_path / "Local"
    files = old_layout(data)
    other_disk(monkeypatch, data)
    real_unlink = Path.unlink

    def held(self, *args, **kwargs):  # a virus scanner has it open, on Windows
        if self.name == "deno.exe" and self.parent == data / "tools":
            raise PermissionError(32, "The file is in use")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", held)
    assert not paths.move_in(data / "tools", local / "tools")
    assert (local / "tools" / "deno.exe").read_bytes() == b"MZ deno" and (data / "tools" / "deno.exe").exists()
    monkeypatch.setattr(Path, "unlink", real_unlink)
    assert paths.move_in(data / "tools", local / "tools")
    assert tree(local / "tools") == {k[len("tools/"):]: v for k, v in files.items() if k.startswith("tools/")}
    assert not (data / "tools").exists()


@pytest.mark.parametrize("where", ["same", "inside", "around"])
def test_a_folder_never_moves_into_itself(tmp_path, where):
    data = tmp_path / "BurnIT"
    files = old_layout(data)
    old = data / "audio"
    paths.move_in(old, {"same": old, "inside": old / "x", "around": data}[where], skip=paths.THROWAWAY)
    assert {k: v for k, v in tree(data).items() if k in files} == files  # nothing lost
    assert (old / "work").exists()  # nor anything thrown away


@pytest.mark.skipif(not FFMPEG.available, reason="ffmpeg isn't available")
def test_the_app_finds_its_songs_where_they_moved_to(tmp_path):
    import urllib.request

    from burnit.app import create, real_engines
    from burnit.cache import AudioCache

    data, local = tmp_path / "Roaming", tmp_path / "Local"
    old = AudioCache(data / "audio")  # what an older BurnIT kept
    FFMPEG.synth(old.path("song1"), "song", 5)
    old.save_meta("song1", {"duration": 5.0, "lufs": -14.0})
    old.art("song1").parent.mkdir(parents=True, exist_ok=True)
    old.art("song1").write_bytes(b"\xff\xd8\xff a song's picture")
    (data / "tools").mkdir()
    (data / "tools" / "yt-dlp").write_bytes(b"yt-dlp")

    app = create(data=data, local=local, demo=True, pace=0.01)
    try:
        assert app.data == data and app.local == local and app.cache.folder == local / "audio"
        assert app.cache.path("song1").is_file() and app.cache.meta("song1")["lufs"] == -14.0
        assert app.cache.art_keys() >= {"song1"}
        with urllib.request.urlopen(app.server.url + app.server.media_base + "/art/song1", timeout=10) as r:
            assert r.read().endswith(b"picture")
        assert (app.data / "settings.json").exists() or (app.data / "library.json").exists()
        assert not (local / "settings.json").exists() and not (local / "library.json").exists()
        assert not (data / "audio").exists() and (local / "tools" / "yt-dlp").read_bytes() == b"yt-dlp"
    finally:
        app.server.stop()

    engines = real_engines(local, FFMPEG)
    assert engines.tools.folder == local / "tools" and engines.downloader._work == local / "audio" / "work"


def test_given_one_folder_the_app_keeps_everything_in_it(tmp_path):
    from burnit.app import create

    app = create(data=tmp_path, demo=True, pace=0.01)
    try:
        assert app.local == tmp_path and app.cache.folder == tmp_path / "audio"
    finally:
        app.server.stop()


@pytest.mark.parametrize("demo", [True, False])
def test_started_normally_the_app_uses_both_folders(tmp_path, monkeypatch, demo):
    from burnit import app as app_module

    roaming, local = tmp_path / "Roaming" / "BurnIT", tmp_path / "Local" / "BurnIT"
    monkeypatch.setattr(paths, "data_dir", lambda: roaming)
    monkeypatch.setattr(paths, "local_dir", lambda: local)
    if not demo:  # no real burner or downloads in a test
        monkeypatch.setattr(app_module, "real_engines", lambda where, ffmpeg: app_module.Engines(
            resolver=None, downloader=None, burner=None, reader=None, tools=where))
        monkeypatch.setattr(app_module, "KeepAwake", lambda: None)
        monkeypatch.setattr(app_module, "Controller", lambda engines, *args, **kwargs: types.SimpleNamespace(
            cover_path=None, engines=engines, kwargs=kwargs))
    sub = "demo" if demo else ""
    old_layout(roaming / sub)
    app = app_module.create(demo=demo, pace=0.01)
    try:
        assert app.data == roaming / sub and app.local == local / sub
        assert app.cache.folder == local / sub / "audio" and app.cache.path("abc123").is_file()
        assert not (roaming / sub / "audio").exists() and (roaming / sub / "library.json").exists()
        assert not (local / sub / "library.json").exists()
        if not demo:
            assert app.engines.tools == local and (local / "tools" / "deno.exe").exists()  # real_engines adds "tools"
            assert app.controller.kwargs["data_dir"] == roaming  # the library, settings, covers and logs
    finally:
        app.server.stop()
