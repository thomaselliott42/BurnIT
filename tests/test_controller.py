"""Drives the controller through whole journeys with the demo engine running fast."""

import copy
import dataclasses
import html
import json
import threading
import time
from pathlib import Path

import pytest

from burnit.api import Api
from burnit.audio import SECTOR, Ffmpeg
from burnit.cache import AudioCache
from burnit.controller import Controller
from burnit.engines import Cancelled, EngineError
from burnit.engines.demo import DemoBurner, demo_engines, seed_library
from burnit.cdtext import disc_performer
from burnit.library import Library
from burnit.publisher import StatePublisher
from burnit.settings import Settings

YT = "https://www.youtube.com/watch?v="
FFMPEG = Ffmpeg()
needs_ffmpeg = pytest.mark.skipif(not FFMPEG.available, reason="ffmpeg isn't available")


def make(tmp_path, setup_done=True, blank=True, **values):
    settings = Settings(tmp_path / "settings.json")
    settings.set("setup_done", setup_done)
    for key, value in values.items():
        settings.set(key, value)
    library = Library(tmp_path / "library.json")
    engines = demo_engines(settings, FFMPEG, pace=0.01)
    if blank:
        engines.burner.close_tray("D:")  # swap the demo's music CD for a blank one
    cache = AudioCache(tmp_path / "audio")
    controller = Controller(engines, settings, library, cache, FFMPEG, data_dir=tmp_path, media_base="/media/x")
    return controller, settings, library


def wait_for(controller, check, timeout=15.0):
    deadline = time.monotonic() + timeout
    snap = controller.snapshot()
    while time.monotonic() < deadline:
        snap = controller.snapshot()
        if check(snap):
            return snap
        time.sleep(0.01)
    raise AssertionError(f"timed out: phase={snap['phase']} statuses={statuses(snap)} notice={snap['notice']}")


def hold(engine, method):
    """Make every call to engine.method wait until the returned event is set."""
    original = getattr(engine, method)
    release = threading.Event()

    def held(*args, **kwargs):
        release.wait(20)
        return original(*args, **kwargs)

    setattr(engine, method, held)
    return release


def all_ready(snap):
    tracks = snap["disc"]["tracks"]
    return bool(tracks) and all(t["status"] == "ready" for t in tracks)


def statuses(snap):
    return [t["status"] for t in snap["disc"]["tracks"]]


def done(snap):
    return snap["phase"] == "done"


def test_links_are_read_then_downloaded(tmp_path):
    c, _, _ = make(tmp_path)
    assert c.add_link(YT + "aaa")["ok"]
    assert c.add_link(YT + "bbb")["ok"]
    snap = wait_for(c, all_ready)
    tracks = snap["disc"]["tracks"]
    assert all(t["duration"] > 0 and t["title"] != t["url"] for t in tracks)
    assert [t["key"] for t in tracks] == ["aaa", "bbb"]
    assert snap["capacity"]["count"] == 2
    assert snap["capacity"]["used"] == pytest.approx(sum(t["duration"] + 2 for t in tracks))
    if FFMPEG.available:
        assert all(t["has_audio"] for t in tracks)  # the demo makes real audio to listen to


def test_bad_and_duplicate_links_are_refused(tmp_path):
    c, _, _ = make(tmp_path)
    assert not c.add_link("")["ok"]
    assert not c.add_link("https://example.com/song")["ok"]
    assert not c.add_link("javascript:alert(1)")["ok"]
    assert c.add_link("https://youtu.be/abc")["ok"]
    assert not c.add_link("https://music.youtube.com/watch?v=abc")["ok"]  # same video, other address
    assert not c.add_link("https://youtu.be/abc")["ok"]


def test_a_playlist_link_becomes_several_tracks_but_a_watch_link_is_one_song(tmp_path):
    c, _, _ = make(tmp_path)
    c.add_link("https://www.youtube.com/playlist?list=PLdemo")
    snap = wait_for(c, lambda s: len(s["disc"]["tracks"]) == 3 and all_ready(s))
    assert len({t["url"] for t in snap["disc"]["tracks"]}) == 3
    c.add_link(YT + "song1&list=RDsong1")  # copied while a Mix was playing
    snap = wait_for(c, lambda s: len(s["disc"]["tracks"]) == 4 and all_ready(s))


def test_a_playlist_starting_with_a_song_already_here_skips_it(tmp_path):
    c, _, _ = make(tmp_path)
    c.add_link(YT + "aaa")
    wait_for(c, all_ready)
    first = c._engines.resolver.resolve(YT + "aaa")[0]
    others = [first]
    c._engines.resolver.resolve = lambda url: others  # a "playlist" of just that song
    c.add_link("https://www.youtube.com/playlist?list=PLsame")
    snap = wait_for(c, lambda s: s["notice"] and "already on this disc" in s["notice"]["text"])
    assert [t["key"] for t in snap["disc"]["tracks"]] == ["aaa"]


def test_a_private_video_blocks_the_burn_until_it_is_removed(tmp_path):
    c, _, lib = make(tmp_path)
    c.add_link(YT + "good1")
    c.add_link(YT + "private1")
    snap = wait_for(c, lambda s: "error" in statuses(s) and statuses(s).count("ready") == 1)
    bad = next(t for t in snap["disc"]["tracks"] if t["status"] == "error")
    assert bad["error_kind"] == "private"

    assert c.start_burn()["step"] == "problems"
    assert c.snapshot()["phase"] == "download_problems"

    c.remove_track(bad["id"])
    assert c.start_burn()["step"] == "burning"
    wait_for(c, done)
    assert lib.summaries()[0]["count"] == 1


def test_a_disc_of_only_broken_tracks_shows_its_problems(tmp_path):
    c, _, _ = make(tmp_path)
    c.add_link(YT + "private1")
    wait_for(c, lambda s: statuses(s) == ["error"])
    assert c.start_burn()["step"] == "problems"
    assert c.snapshot()["phase"] == "download_problems"
    assert not c.start_burn(skip_failed=True)["ok"]  # nothing left to burn


def test_burn_without_the_broken_tracks_keeps_them_in_the_list(tmp_path):
    c, _, _ = make(tmp_path)
    c.add_link(YT + "good1")
    c.add_link(YT + "private1")
    wait_for(c, lambda s: sorted(statuses(s)) == ["error", "ready"])
    assert c.start_burn(skip_failed=True)["step"] == "burning"
    snap = wait_for(c, done)
    assert snap["done"]["count"] == 1
    assert len(snap["disc"]["tracks"]) == 2


def test_a_dropped_download_can_be_retried(tmp_path):
    c, _, _ = make(tmp_path)
    c.add_link(YT + "flaky1")
    snap = wait_for(c, lambda s: statuses(s) == ["error"])
    track = snap["disc"]["tracks"][0]
    assert track["error_kind"] == "network"
    assert c.retry_track(track["id"])["ok"]
    wait_for(c, all_ready)


def test_a_region_blocked_song_can_be_swapped_for_another_copy(tmp_path):
    c, _, _ = make(tmp_path)
    c.add_link(YT + "region1")
    snap = wait_for(c, lambda s: statuses(s) == ["error"])
    track = snap["disc"]["tracks"][0]
    assert track["error_kind"] == "region"
    assert track["title"] != track["url"]  # we still know what song it was
    assert track["duration"] > 0           # and how long it is
    assert c.find_another(track["id"])["ok"]
    snap = wait_for(c, all_ready)
    swapped = snap["disc"]["tracks"][0]
    assert swapped["title"] == track["title"]           # still the same song
    assert swapped["url"] != track["url"] and swapped["key"] != track["key"]  # from another upload
    assert abs(swapped["duration"] - track["duration"]) < 10


def test_a_burn_saves_the_disc_and_the_next_one_needs_a_new_disc(tmp_path):
    c, _, lib = make(tmp_path)
    for code in ("one", "two", "three"):
        c.add_link(YT + code)
    wait_for(c, all_ready)
    c.rename_disc("  Road   trip '26 ")
    assert c.start_burn()["step"] == "burning"
    snap = wait_for(c, done)
    assert snap["done"]["name"] == "Road trip '26"
    assert snap["done"]["count"] == 3
    saved = lib.get(lib.summaries()[0]["id"])
    assert saved["name"] == "Road trip '26"
    assert [t["key"] for t in saved["tracks"]] == ["one", "two", "three"]

    c.dismiss()
    assert c.start_burn()["step"] == "no_disc"  # the burnt disc is still in the drive
    assert c.continue_burn()["step"] == "burning"
    wait_for(c, done)
    assert len(lib.summaries()) == 2


def test_the_burn_says_which_track_the_laser_is_on(tmp_path):
    c, _, _ = make(tmp_path)
    for code in ("one", "two", "three"):
        c.add_link(YT + code)
    wait_for(c, all_ready)
    c.start_burn()
    seen = set()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        snap = c.snapshot()
        if snap["phase"] == "done":
            break
        b = snap["burn"]
        if b and b["step"] == "burn" and b["current"] is not None:
            seen.add(b["current_key"])
        time.sleep(0.005)
    assert seen == {"one", "two", "three"}


def test_starting_with_a_music_cd_in_the_drive_asks_for_a_blank_one(tmp_path):
    c, _, _ = make(tmp_path, blank=False)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    assert c.start_burn()["step"] == "no_disc"
    assert c.snapshot()["drives"][0]["media"] == "used"
    assert c.continue_burn()["step"] == "burning"
    wait_for(c, done)


def test_no_disc_then_disc_inserted(tmp_path):
    c, _, _ = make(tmp_path, blank=False, demo_no_disc=True)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    assert c.start_burn()["step"] == "no_disc"
    assert c.snapshot()["drives"][0]["media"] == "none"
    assert c.continue_burn()["step"] == "burning"
    wait_for(c, done)


def test_a_failed_burn_reports_where_it_stopped_and_can_be_retried(tmp_path):
    c, settings, _ = make(tmp_path, demo_fail_burn=True)
    for code in ("one", "two", "three", "four", "five", "six"):
        c.add_link(YT + code)
    wait_for(c, all_ready)
    c.start_burn()
    snap = wait_for(c, lambda s: s["phase"] == "burn_failed")
    failure = snap["failure"]
    assert 40 <= failure["percent"] <= 45
    assert 1 <= failure["track_number"] <= 6

    settings.set("demo_fail_burn", False)
    assert c.retry_burn("8")["step"] == "no_disc"  # the ruined disc has to come out first
    assert settings.get("burn_speed") == "16"  # the speed is this drive's, not everyone's
    c.continue_burn()
    assert wait_for(c, done)["done"]["speed"] == "8"


def test_every_burn_leaves_a_log_of_what_the_drive_said(tmp_path):
    c, settings, _ = make(tmp_path, demo_fail_burn=True)
    assert not c.burn_log()["ok"]  # nothing burnt yet
    c.add_link(YT + "one")
    c.add_link(YT + "two")
    wait_for(c, all_ready)
    titles = [t["title"] for t in c.snapshot()["disc"]["tracks"]]
    c.start_burn()
    wait_for(c, lambda s: s["phase"] == "burn_failed")
    logs = list((tmp_path / "logs").glob("burn-*.log"))
    assert len(logs) == 1
    text = logs[0].read_text(encoding="utf-8")
    assert c.burn_log() == {"ok": True, "text": text}
    for expected in ("DVD-RW drive (pretend)", "holding a blank disc", "an audio CD", "Settings: speed 16",
                     "2 tracks:", *titles, "== Converting the audio", "== Burning at speed 16",
                     "   | $ demo-burner", "   | Track 01:", "Errno: 5", "== Failed: The drive reported a write error"):
        assert expected in text, expected
    assert text.index("== Converting") < text.index("== Burning") < text.index("== Failed")

    settings.set("demo_fail_burn", False)
    c.retry_burn("8")
    c.continue_burn()
    wait_for(c, done)
    assert len(list((tmp_path / "logs").glob("burn-*.log"))) == 2
    text = c.burn_log()["text"]
    assert "Burning at speed 8" in text and "Fixating..." in text and text.rstrip().endswith("== Done")


def spy(engine, method, calls):
    """Record each call to engine.method (its arguments, by name where given) and let it run."""
    original = getattr(engine, method)

    def wrapped(*args, **kwargs):
        calls.append((method, args, kwargs))
        return original(*args, **kwargs)

    setattr(engine, method, wrapped)


def burn_two(c):
    c.add_link(YT + "one")
    c.add_link(YT + "two")
    wait_for(c, all_ready)
    c.start_burn()


def test_the_disc_is_checked_after_burning_and_only_then_ejected(tmp_path):
    c, _, lib = make(tmp_path, verify=True, eject=True)
    calls = []
    for engine, method in ((c._engines.burner, "burn"), (c._engines.burner, "eject"), (c._engines.reader, "check")):
        spy(engine, method, calls)
    steps = []  # what the window was showing while it checked
    check = c._engines.reader.check
    c._engines.reader.check = lambda *a, **k: steps.append(c.snapshot()["burn"]["step"]) or check(*a, **k)
    burn_two(c)
    snap = wait_for(c, done)
    assert steps == ["verify"]
    assert [name for name, _a, _k in calls] == ["burn", "check", "eject"]
    burn_args, check_args = calls[0][1], calls[1][1]
    assert burn_args[4] is True and burn_args[5] is False  # verify asked for, but the burner mustn't eject
    expected, files, mode = check_args[1], check_args[2], check_args[3]
    assert mode == "audio" and files == [] and len(expected) == 2
    assert all(3.9 < length < 4.1 for length in expected)  # from the converted files (the demo's are 4 seconds)
    assert snap["done"]["checked"] is True and snap["done"]["unchecked"] == ""
    assert not lib.is_empty()
    text = c.burn_log()["text"]
    assert text.index("== Finishing") < text.index("== Checking the disc") < text.index("The disc reads back properly.")
    assert "Track 2: start, middle and end read fine" in text


def test_a_disc_that_doesnt_read_back_says_so_and_can_be_burned_again_slower(tmp_path):
    c, settings, lib = make(tmp_path, verify=True, demo_fail_check=True)
    burn_two(c)
    snap = wait_for(c, lambda s: s["phase"] == "burn_failed")
    failure = snap["failure"]
    assert failure["after_burn"] is True and failure["before_burn"] is False
    assert failure["message"] == "Track 2 wouldn’t read back in the middle."
    assert lib.is_empty()  # it isn't a disc worth keeping a record of
    assert "== Failed checking the disc: Track 2" in c.burn_log()["text"]

    settings.set("demo_fail_check", False)
    assert c.retry_burn("8")["step"] == "no_disc"  # the bad disc has to come out first
    c.continue_burn()
    snap = wait_for(c, done)
    assert snap["done"]["checked"] is True and snap["done"]["speed"] == "8"


def test_with_the_check_off_nothing_is_read_back(tmp_path):
    c, _, _ = make(tmp_path, verify=False, eject=True)
    calls = []
    spy(c._engines.burner, "burn", calls)
    spy(c._engines.reader, "check", calls)
    burn_two(c)
    snap = wait_for(c, done)
    assert [name for name, _a, _k in calls] == ["burn"]
    assert calls[0][1][5] is True  # the burner ejects it itself
    assert snap["done"]["checked"] is False and snap["done"]["unchecked"] == ""


def test_a_burner_that_checks_as_it_burns_is_trusted(tmp_path):
    c, _, _ = make(tmp_path, verify=True, eject=True)
    c._engines.burner.verifies_itself = True  # like drutil on a Mac
    calls = []
    spy(c._engines.burner, "burn", calls)
    spy(c._engines.reader, "check", calls)
    burn_two(c)
    snap = wait_for(c, done)
    assert [name for name, _a, _k in calls] == ["burn"]
    assert calls[0][1][4] is True and calls[0][1][5] is True
    assert snap["done"]["checked"] is True


def test_skipping_the_check_or_being_unable_to_check_still_finishes_the_burn(tmp_path):
    c, _, lib = make(tmp_path, verify=True)
    started = threading.Event()

    def slow_check(drive_id, expected, files, mode, cancel, log=None):
        started.set()
        if cancel.wait(10):
            raise Cancelled()

    c._engines.reader.check = slow_check
    burn_two(c)
    assert started.wait(15)
    assert c.snapshot()["burn"]["step"] == "verify"
    assert c.cancel_burn()["ok"]  # "Skip the check"
    snap = wait_for(c, done)
    assert snap["done"]["checked"] is False
    assert snap["done"]["unchecked"] == "The check was stopped before it finished."
    assert len(lib.summaries()) == 1


def test_a_disc_that_cant_be_checked_here_says_why_on_the_done_screen(tmp_path):
    c, _, _ = make(tmp_path, verify=True)

    def cant(drive_id, expected, files, mode, cancel, log=None):
        raise EngineError("unchecked", "Install cdparanoia to check discs after burning.")

    c._engines.reader.check = cant
    burn_two(c)
    snap = wait_for(c, done)
    assert snap["done"]["checked"] is False
    assert snap["done"]["unchecked"] == "Install cdparanoia to check discs after burning."
    assert "Not checked: Install cdparanoia" in c.burn_log()["text"]


def test_an_mp3_disc_is_checked_by_its_files(tmp_path):
    c, _, _ = make(tmp_path, verify=True)
    assert c.set_mode("mp3")["ok"]
    calls = []
    spy(c._engines.reader, "check", calls)
    burn_two(c)
    snap = wait_for(c, done)
    expected, files, mode = calls[0][1][1:4]
    assert mode == "mp3" and expected == []
    assert [name[:3] for name, _size in files] == ["01 ", "02 "] and all(size > 0 for _name, size in files)
    assert snap["done"]["checked"] is True


def test_song_names_go_on_audio_cds_where_the_burner_can(tmp_path):
    c, settings, _ = make(tmp_path)
    burner = c._engines.burner
    assert c.snapshot()["cd_text"] == {"able": True, "why": ""}
    burn_two(c)
    wait_for(c, done)
    assert burner.last_cd_text is True
    assert "song names (CD-Text) on" in c.burn_log()["text"]

    settings.set("cd_text", False)
    c.new_disc()
    burner.close_tray("D:")  # a fresh blank disc
    burn_two(c)
    wait_for(c, done)
    assert burner.last_cd_text is False

    settings.set("cd_text", True)
    c.new_disc()
    c.set_mode("mp3")
    burner.close_tray("D:")
    burn_two(c)
    wait_for(c, done)
    assert burner.last_cd_text is False  # an MP3 CD's names are in its files' tags
    assert "not on an MP3 CD" in c.burn_log()["text"]


def test_a_burner_that_cant_write_song_names_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(DemoBurner, "cd_text", lambda self: (False, "Not with this tool."))
    c, _, _ = make(tmp_path)
    assert c.snapshot()["cd_text"] == {"able": False, "why": "Not with this tool."}
    burn_two(c)
    wait_for(c, done)
    assert c._engines.burner.last_cd_text is False
    assert "on, but not here: Not with this tool." in c.burn_log()["text"]


def drive_speed(c):
    return c.snapshot()["drives"][0]["speed"]


def test_each_drive_remembers_the_speed_that_works_for_it(tmp_path):
    c, settings, _ = make(tmp_path, burn_speed="max", demo_fail_burn=True)
    assert drive_speed(c) == {"speed": "max", "why": "settings", "failed": "", "maker": ""}
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    c.start_burn()
    assert c.snapshot()["burn"]["speed"] == "max"
    wait_for(c, lambda s: s["phase"] == "burn_failed")
    # One step slower next time, for this drive and for this maker's discs.
    assert c.snapshot()["drives"][0]["maker"] == ""  # the ruined disc is no longer blank
    assert drive_speed(c) == {"speed": "24", "why": "failed", "failed": "max", "maker": ""}
    assert "Next time this drive starts at speed 24." in c.burn_log()["text"]
    c.retry_burn("24")
    c.continue_burn()  # a blank disc from the same maker goes in
    wait_for(c, lambda s: s["phase"] == "burn_failed")
    assert drive_speed(c)["speed"] == "16"

    settings.set("demo_fail_burn", False)
    c.retry_burn("16")
    c.continue_burn()
    assert wait_for(c, done)["done"]["speed"] == "16"
    c.dismiss()
    c._engines.burner.close_tray("D:")  # another blank one
    c._refresh_drives()
    assert drive_speed(c) == {"speed": "16", "why": "worked", "failed": "", "maker": "Pretend Media"}
    assert settings.get("burn_speed") == "max"  # still where drives with no record start

    # Remembered between runs, in the data folder.
    saved = json.loads((tmp_path / "drive-speeds.json").read_text(encoding="utf-8"))
    record = saved["drives"]["DVD-RW drive (pretend)"]
    assert record["good"] == "16" and record["bad"] == ["max", "24"]
    assert record["makers"]["Pretend Media"]["speed"] == "16"
    again, _, _ = make(tmp_path)
    assert drive_speed(again)["speed"] == "16"


def test_the_burner_list_can_change_a_drives_speed(tmp_path):
    c, settings, _ = make(tmp_path)
    assert Api(c).set_drive_speed("fast") == {"ok": False, "message": "That isn’t a burn speed."}
    assert Api(c).set_drive_speed("24")["ok"]
    assert drive_speed(c) == {"speed": "24", "why": "chosen", "failed": "", "maker": "Pretend Media"}
    assert settings.get("burn_speed") == "16"
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    c.start_burn()
    assert Api(c).set_drive_speed("8") == {"ok": False, "message": "Wait for this burn to finish first."}
    assert wait_for(c, done)["done"]["speed"] == "24"
    assert "Speed for this drive and these discs: 24 (chosen for this drive)" in c.burn_log()["text"]


class CountingAwake:
    def __init__(self):
        self.starts = self.stops = 0

    def start(self):
        self.starts += 1

    def stop(self):
        self.stops += 1


def waiting_for_copy(n):
    return lambda s: s["phase"] == "no_disc" and s["run"] and s["run"]["waiting"] and s["run"]["copy"] == n


def scripted_burns(c, script):
    """Each burn() call does the next thing in script: "ok", "fail", or "hold" (wait to be cancelled)."""
    calls, original = [], c._engines.burner.burn

    def burn(drive_id, items, mode, speed, verify, eject, label, progress, cancel, log=None, cd_text=False):
        what = script[len(calls)] if len(calls) < len(script) else "ok"
        calls.append({"eject": eject, "speed": speed, "items": items, "drive": drive_id})
        if what == "fail":
            raise EngineError("burn", "The drive reported a write error and stopped.")
        if what == "hold":
            progress(0.3)
            cancel.wait(20)
            raise Cancelled()
        return original(drive_id, items, mode, speed, verify, eject, label, progress, cancel, log=log, cd_text=cd_text)

    c._engines.burner.burn = burn
    return calls


def test_several_copies_convert_once_and_ask_for_each_blank_disc(tmp_path):
    c, _, lib = make(tmp_path, auto_start=False, verify=False, eject=False)
    c._awake = awake = CountingAwake()
    converts = []
    convert = c._convert
    c._convert = lambda *a, **k: converts.append(1) or convert(*a, **k)
    burns = scripted_burns(c, [])
    assert Api(c).set_copies(0)["message"] == "Make between 1 and 10 copies."
    assert Api(c).set_copies("3")["ok"] and c.snapshot()["copies"] == 3
    burn_two(c)
    snap = wait_for(c, waiting_for_copy(2))
    assert snap["run"] == {"copies": 3, "copy": 2, "round": 1, "burned": 1, "waiting": True, "choosing": False}
    assert Api(c).set_copies(5)["message"] == "Wait for these copies to finish first."
    c.continue_burn()  # the next blank disc
    wait_for(c, waiting_for_copy(3))
    c.continue_burn()
    snap = wait_for(c, done)
    assert (snap["done"]["copies"], snap["done"]["wanted"], snap["done"]["skipped"]) == (3, 3, 0)
    assert len(converts) == 1 and len(burns) == 3
    assert [b["items"] for b in burns[1:]] == [burns[0]["items"]] * 2  # the same converted audio
    assert [b["eject"] for b in burns] == [True, True, False]  # out between copies; the last as set
    snap = wait_for(c, lambda s: s["run"] is None)  # the run tidies up just after
    assert (awake.starts, awake.stops) == (1, 1)  # awake for the whole run
    assert len(lib.summaries()) == 1 and snap["copies"] == 1
    text = c.burn_log()["text"]
    assert "== Copy 1 of 3" in text and "== Copy 3 of 3" in text and "== Done: 3 of 3 copies" in text


def test_with_auto_start_the_next_copy_starts_when_a_blank_disc_goes_in(tmp_path):
    c, _, _ = make(tmp_path, auto_start=True)
    c.set_copies(2)
    burn_two(c)
    wait_for(c, waiting_for_copy(2))
    c._engines.burner.close_tray("D:")  # someone puts in a blank disc; the watcher notices
    snap = wait_for(c, done, timeout=20)
    assert snap["done"]["copies"] == 2


def test_cancelling_stops_the_copies_not_yet_started(tmp_path):
    c, _, lib = make(tmp_path, auto_start=False)
    scripted_burns(c, ["ok", "hold"])
    c.set_copies(3)
    burn_two(c)
    wait_for(c, waiting_for_copy(2))
    c.continue_burn()
    wait_for(c, lambda s: s["burn"] and s["burn"]["step"] == "burn" and s["burn"]["written"] > 0)
    assert c.cancel_burn()["ok"]
    snap = wait_for(c, done)
    assert (snap["done"]["copies"], snap["done"]["wanted"]) == (1, 3)
    assert "can’t be used" in snap["notice"]["text"]
    assert len(lib.summaries()) == 1


def test_a_failed_copy_can_be_tried_again_or_skipped(tmp_path):
    c, _, _ = make(tmp_path, auto_start=False, verify=False)
    burns = scripted_burns(c, ["ok", "fail", "ok", "fail"])
    c.set_copies(3)
    burn_two(c)
    wait_for(c, waiting_for_copy(2))
    c.continue_burn()
    snap = wait_for(c, lambda s: s["phase"] == "burn_failed")
    assert snap["run"]["choosing"] and (snap["failure"]["copy"], snap["failure"]["copies"]) == (2, 3)
    assert Api(c).retry_burn("8")["step"] == "no_disc"
    wait_for(c, waiting_for_copy(2))
    c.continue_burn()
    wait_for(c, waiting_for_copy(3))
    assert burns[2]["speed"] == "8"
    c.continue_burn()
    wait_for(c, lambda s: s["phase"] == "burn_failed" and s["run"]["copy"] == 3)
    assert Api(c).skip_copy()["ok"]  # the last one: nothing left to burn
    snap = wait_for(c, done)
    assert (snap["done"]["copies"], snap["done"]["wanted"], snap["done"]["skipped"]) == (2, 3, 1)
    assert len(burns) == 4


def test_skipping_a_failed_copy_asks_for_the_next_one(tmp_path):
    c, _, _ = make(tmp_path, auto_start=False, verify=False)
    scripted_burns(c, ["fail"])
    c.set_copies(2)
    burn_two(c)
    wait_for(c, lambda s: s["phase"] == "burn_failed")
    assert c.skip_copy()["ok"]
    snap = c.snapshot()  # at once, not when the burn's thread gets round to it
    assert snap["phase"] == "no_disc" and (snap["run"]["copy"], snap["run"]["burned"]) == (2, 0)
    c.continue_burn()
    snap = wait_for(c, done)
    assert (snap["done"]["copies"], snap["done"]["wanted"], snap["done"]["skipped"]) == (1, 2, 1)


def test_stopping_after_a_failed_copy_or_leaving_the_disc_screen(tmp_path):
    c, _, lib = make(tmp_path, auto_start=False)
    scripted_burns(c, ["fail"])
    c.set_copies(2)
    burn_two(c)
    wait_for(c, lambda s: s["phase"] == "burn_failed" and s["run"] and s["run"]["choosing"])
    assert Api(c).stop_copies()["ok"]
    snap = wait_for(c, lambda s: s["phase"] == "idle" and s["run"] is None)
    assert snap["notice"]["text"] == "Stopped. No copies were burned." and lib.is_empty()

    c.set_copies(3)
    c.start_burn()  # the failed disc is still in
    c.continue_burn()
    wait_for(c, waiting_for_copy(2))
    assert c.dismiss()["ok"]  # back to the tracks: the copies stop, and the one burned is kept
    snap = wait_for(c, lambda s: s["run"] is None)
    assert snap["phase"] == "idle" and snap["notice"]["text"].startswith("Stopped after 1 of 3 copies")
    assert len(lib.summaries()) == 1
    assert not Api(c).skip_copy()["ok"] and not Api(c).stop_copies()["ok"]


def test_the_done_screen_can_burn_more(tmp_path):
    c, _, lib = make(tmp_path, auto_start=False)
    burn_two(c)
    wait_for(c, done)
    assert Api(c).burn_more(11)["message"] == "Make between 1 and 10 copies."
    assert Api(c).burn_more(2) == {"ok": True, "step": "no_disc"}  # the disc just burned is still in
    assert c.snapshot()["copies"] == 2
    c.continue_burn()
    wait_for(c, waiting_for_copy(2))
    c.continue_burn()
    snap = wait_for(c, done)
    assert snap["done"]["copies"] == 2 and len(lib.summaries()) == 2


def timed_burns(c, fail_on=()):
    """Record when each burn() starts and ends, on which drive; burns on drives in fail_on fail once."""
    calls, original, failed = [], c._engines.burner.burn, set()

    def burn(drive_id, items, mode, speed, verify, eject, label, progress, cancel, log=None, cd_text=False):
        call = {"drive": drive_id, "start": time.monotonic(), "end": None}
        calls.append(call)
        try:
            if drive_id in fail_on and drive_id not in failed:
                failed.add(drive_id)
                progress(0.4)
                raise EngineError("burn", "The drive reported a write error and stopped.")
            return original(drive_id, items, mode, speed, verify, eject, label, progress, cancel, log=log,
                            cd_text=cd_text)
        finally:
            call["end"] = time.monotonic()

    c._engines.burner.burn = burn
    return calls


def test_a_burner_can_be_picked_or_every_burner_at_once(tmp_path):
    c, settings, _ = make(tmp_path)
    assert not c.choose_drive("all")["ok"]  # there's only one
    assert not c.choose_drive("Z:")["ok"]
    settings.set("demo_two_drives", True)
    c.refresh_drives()
    snap = c.snapshot()
    assert [d["id"] for d in snap["drives"]] == ["D:", "E:"] and snap["drive_choice"] == "D:"
    assert Api(c).choose_drive("E:")["ok"] and c.snapshot()["drive_choice"] == "E:"
    c._engines.burner.close_tray("E:")
    calls = timed_burns(c)
    burn_two(c)
    wait_for(c, done)
    assert [x["drive"] for x in calls] == ["E:"]  # the one picked, not the first
    assert c.choose_drive("all")["ok"]
    snap = c.snapshot()
    assert snap["drive_choice"] == "all" and snap["copies"] == 2  # a disc in each, to start with
    assert "Burning on every burner at once" not in c.burn_log()["text"]


def test_every_burner_at_once_burns_copies_side_by_side(tmp_path):
    c, _, lib = make(tmp_path, demo_two_drives=True, auto_start=False, verify=True)
    c.refresh_drives()
    c._engines.burner.close_tray("E:")
    assert c.choose_drive("all")["ok"] and c.set_copies(3)["ok"]
    calls = timed_burns(c)
    burn_two(c)
    snap = wait_for(c, lambda s: s["phase"] == "burning" and len((s["burn"] or {}).get("burners") or []) == 2)
    assert snap["run"]["copy"] == 1 and snap["run"]["round"] == 2  # copies 1 and 2, at once
    snap = wait_for(c, waiting_for_copy(3))
    first, second = calls
    assert {first["drive"], second["drive"]} == {"D:", "E:"}
    assert second["start"] < first["end"] and first["start"] < second["end"]  # at the same time
    assert snap["run"]["burned"] == 2
    c.continue_burn()  # closes both trays: one copy is left, so it burns on one
    snap = wait_for(c, done)
    assert len(calls) == 3 and snap["done"]["copies"] == 3 and snap["done"]["checked"]
    text = c.burn_log()["text"]
    assert "Burning on every burner at once" in text and "Copies 1–2 of 3, on D:, E:" in text
    assert "[D:] " in text and "[E:] " in text  # each burner's lines say which burner said them
    assert len(lib.summaries()) == 1


def test_every_burner_at_once_waits_for_a_disc_in_each(tmp_path):
    c, _, _ = make(tmp_path, demo_two_drives=True, auto_start=True, verify=False)
    c.refresh_drives()
    c.choose_drive("all")
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    assert c.start_burn()["step"] == "no_disc"  # D: has a blank disc, E: is empty: wait for both
    time.sleep(0.2)
    assert c.snapshot()["phase"] == "no_disc"
    c._engines.burner.close_tray("E:")  # the watcher sees it, and they start together
    snap = wait_for(c, lambda s: s["phase"] == "burning" and len((s["burn"] or {}).get("burners") or []) == 2,
                    timeout=20)
    assert snap["run"]["round"] == 2
    wait_for(c, done)

    # "Disc's in" goes with what there is
    c.new_disc()
    c.choose_drive("all")
    c.add_link(YT + "two")
    wait_for(c, all_ready)
    c._engines.burner.close_tray("D:")
    assert c.start_burn()["step"] == "no_disc"  # E: still holds the disc just burned
    c._engines.burner.close_tray = lambda drive_id: None  # the person closes D:'s tray only
    assert c.continue_burn()["step"] == "burning"
    snap = wait_for(c, waiting_for_copy(2))
    assert snap["run"]["burned"] == 1


def test_when_one_burner_fails_its_copy_can_be_tried_again(tmp_path):
    c, _, _ = make(tmp_path, demo_two_drives=True, auto_start=False, verify=False)
    c.refresh_drives()
    c._engines.burner.close_tray("E:")
    c.choose_drive("all")
    calls = timed_burns(c, fail_on={"E:"})
    burn_two(c)
    snap = wait_for(c, lambda s: s["phase"] == "burn_failed")
    assert snap["run"]["choosing"] and snap["run"]["burned"] == 1
    assert snap["run"]["copy"] == 2 and snap["run"]["round"] == 1  # the one that failed: copy 2
    assert snap["failure"]["drive"] == "E:"
    assert snap["drives"][1]["speed"]["why"] == "failed"  # E: starts slower next time; D: is fine
    assert snap["drives"][0]["speed"]["why"] == "worked"
    assert c.retry_burn()["step"] == "no_disc"
    c.continue_burn()
    snap = wait_for(c, done)
    assert snap["done"]["copies"] == 2 and len(calls) == 3


def test_the_capacity_comes_from_the_blank_disc_in_the_drive(tmp_path):
    c, settings, _ = make(tmp_path, blank=False)
    assert c.snapshot()["capacity"]["capacity"] == 80 * 60  # a music CD is in: the setting it is
    c._engines.burner.close_tray("D:")  # a blank one goes in
    c._refresh_drives()
    cap = c.snapshot()["capacity"]
    assert cap["capacity"] == 359847 / 75 and cap["from_disc"]  # a real 80-minute disc: 79:57.96
    settings.set("disc_minutes", 74)
    assert c.snapshot()["capacity"]["capacity"] == 359847 / 75  # what the disc says wins


def test_music_too_long_for_the_disc_that_goes_in_is_stopped_before_burning(tmp_path):
    c, settings, lib = make(tmp_path, blank=False, auto_start=False)
    for code in ("one", "two", "three", "four", "five", "six"):
        c.add_link(YT + code)
    wait_for(c, all_ready)
    assert c.snapshot()["capacity"]["used"] > 21 * 60
    assert c.start_burn()["step"] == "no_disc"
    settings.set("demo_mini_disc", True)  # an 8 cm mini CD-R goes in: 21 minutes
    assert c.continue_burn()["step"] == "too_small"
    snap = c.snapshot()
    assert snap["phase"] == "idle" and snap["notice"]["tone"] == "error"
    assert snap["notice"]["text"].startswith("The blank disc in the drive holds 21:00, but these tracks need ")
    assert snap["capacity"]["over"] and snap["capacity"]["from_disc"]
    assert not c.start_burn()["ok"]  # too long, as with a disc that's overfilled
    assert lib.is_empty()


def test_a_copy_waits_for_a_disc_big_enough(tmp_path):
    c, settings, _ = make(tmp_path, auto_start=False)
    c.set_copies(2)
    burn_two(c)
    wait_for(c, waiting_for_copy(2))
    settings.set("demo_mini_disc", True)  # the next blank disc is an 8 cm mini, too small for these
    c._disc.tracks[0].duration = 30 * 60
    assert c.continue_burn()["step"] == "too_small"
    snap = c.snapshot()
    assert snap["phase"] == "no_disc" and snap["run"]["waiting"] and "holds 21:00" in snap["notice"]["text"]
    settings.set("demo_mini_disc", False)
    assert c.continue_burn()["step"] == "burning"
    assert wait_for(c, done)["done"]["copies"] == 2


def test_an_mp3_cd_has_to_fit_the_blank_disc_too(tmp_path):
    c, settings, _ = make(tmp_path, blank=False, auto_start=False, verify=False)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    c.set_mode("mp3")
    c._disc.tracks[0].duration = 2 * 3600  # 275 MB at 320 kbps: plenty of room on a 700 MB CD
    assert c.start_burn()["step"] == "no_disc"
    settings.set("demo_mini_disc", True)  # an 8 cm mini CD-R goes in: 21 minutes, or 185 MB of files
    assert c.continue_burn()["step"] == "too_small"
    snap = c.snapshot()
    assert snap["phase"] == "idle" and snap["notice"]["text"] == (
        "The blank disc in the drive holds 185 MB, but these tracks need 275 MB. Remove a few, or put in a bigger disc.")
    assert snap["capacity"]["over"] and snap["capacity"]["from_disc"]


def test_copies_waiting_for_a_disc_wait_on_when_the_burner_is_unplugged(tmp_path):
    c, _, _ = make(tmp_path, auto_start=False, verify=False)
    c.set_copies(2)
    burn_two(c)
    wait_for(c, waiting_for_copy(2))
    burner = c._engines.burner
    plugged_in = burner.drives
    burner.drives = lambda: []  # a USB burner, unplugged
    assert c.continue_burn()["step"] == "no_drive"
    snap = c.snapshot()
    assert snap["phase"] == "no_disc" and snap["run"]["waiting"]  # still asking for copy 2
    assert snap["notice"]["text"] == "No CD burner found. Plug one in and try again."
    assert c.start_burn() == {"ok": False, "message": "Wait for these copies to finish first."}
    burner.drives = plugged_in
    burner.close_tray("D:")
    assert c.continue_burn()["step"] == "burning"
    assert wait_for(c, done)["done"]["copies"] == 2


def rewritable(burner, ejects):
    """The demo's used discs become CD-RWs. ejects: wiping one pushes it out, as a Mac's drutil
    does. Returns the burners wiped, in order."""
    real_drives, real_erase, wiped = burner.drives, burner.erase, []

    def drives():
        return [dataclasses.replace(d, rewritable=d.media == "used") for d in real_drives()]

    def erase(drive_id, progress, cancel, log=None):
        wiped.append(drive_id)
        real_erase(drive_id, progress, cancel, log=log)
        if ejects:
            with burner._lock:
                burner._media[drive_id] = "none"

    burner.drives, burner.erase = drives, erase
    return wiped


def test_a_cd_rw_that_comes_out_once_wiped_keeps_the_copies_asked_for(tmp_path):
    c, _, _ = make(tmp_path, auto_start=False, verify=False, blank=False)  # a CD-RW with music on it
    rewritable(c._engines.burner, ejects=True)
    c.refresh_drives()
    c.set_copies(3)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    assert c.start_burn()["step"] == "no_disc"
    assert c.erase_and_burn()["step"] == "burning"
    snap = wait_for(c, lambda s: s["phase"] == "no_disc" and s["run"] and s["run"]["waiting"])
    assert snap["notice"]["text"] == "The disc is wiped. Put it back in to burn."
    assert snap["run"]["copies"] == 3 and snap["run"]["burned"] == 0
    c._engines.burner.close_tray("D:")  # it goes back in
    assert c.continue_burn()["step"] == "burning"
    wait_for(c, waiting_for_copy(2))
    c.stop_copies()
    snap = wait_for(c, done)
    assert (snap["done"]["copies"], snap["done"]["wanted"]) == (1, 3)


def test_a_cd_rw_is_wiped_in_the_burner_its_in(tmp_path):
    # One burner picked: E: has the CD-RW, and D: a music CD. Once wiped, it stays in and burns.
    c, _, _ = make(tmp_path, auto_start=False, verify=False, blank=False, demo_two_drives=True)
    burner = c._engines.burner
    with burner._lock:
        burner._media["E:"] = "used"
    wiped = rewritable(burner, ejects=False)  # on Windows and Linux it stays in
    c.refresh_drives()
    c.choose_drive("E:")
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    assert c.start_burn()["step"] == "no_disc"
    assert c.erase_and_burn()["step"] == "burning"
    wait_for(c, done)
    assert wiped == ["E:"] and burner.media("E:") == "used"

    # Every burner at once: the CD-RW wiped between copies is the one in D:, not the first burner used.
    c, _, _ = make(tmp_path / "every", auto_start=False, verify=False, blank=False, demo_two_drives=True)
    burner = c._engines.burner
    with burner._lock:
        burner._media["E:"] = "blank"
    wiped = rewritable(burner, ejects=False)
    burner.close_tray = lambda drive_id: None  # the trays are shut by hand
    c.refresh_drives()
    c.choose_drive("all")
    c.set_copies(3)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    assert c.start_burn()["step"] == "no_disc"
    assert c.continue_burn()["step"] == "burning"  # starts on E:, the one with a blank disc
    wait_for(c, waiting_for_copy(2))
    assert c.erase_and_burn()["step"] == "burning"
    snap = wait_for(c, waiting_for_copy(3))
    assert wiped == ["D:"] and snap["run"]["burned"] == 2
    c.stop_copies()
    wait_for(c, done)


def test_a_drive_speed_that_cant_be_saved_never_stops_the_burn(tmp_path, monkeypatch):
    from burnit import speeds

    def unwritable(path, data):
        raise PermissionError(13, "Permission denied", str(path))  # open in another program, say

    monkeypatch.setattr(speeds, "write_json", unwritable)
    c, _, lib = make(tmp_path, verify=False)
    burn_two(c)
    assert wait_for(c, done)["done"]["copies"] == 1 and len(lib.summaries()) == 1
    (tmp_path / "failing").mkdir()
    c, _, _ = make(tmp_path / "failing", verify=False, demo_fail_burn=True)
    burn_two(c)
    snap = wait_for(c, lambda s: s["phase"] == "burn_failed")
    assert snap["drives"][0]["speed"]["why"] == "failed"  # kept until BurnIT closes, all the same


def test_every_burner_that_fails_starts_slower_next_time(tmp_path):
    c, _, _ = make(tmp_path, demo_two_drives=True, auto_start=False, verify=False, burn_speed="24")
    c.refresh_drives()
    c._engines.burner.close_tray("E:")
    c.choose_drive("all")
    c.set_copies(2)
    timed_burns(c, fail_on={"D:", "E:"})
    burn_two(c)
    snap = wait_for(c, lambda s: s["phase"] == "burn_failed")
    assert snap["run"]["round"] == 2
    assert [(d["speed"]["why"], d["speed"]["speed"]) for d in snap["drives"]] == [("failed", "16")] * 2
    assert "Next time E: starts at speed 16." in c.burn_log()["text"]
    c.dismiss()


def test_a_burner_that_failed_doesnt_hold_the_burning_screen_back(tmp_path):
    c, _, _ = make(tmp_path, demo_two_drives=True, auto_start=False, verify=True)
    c.refresh_drives()
    c._engines.burner.close_tray("E:")
    c.choose_drive("all")
    c.set_copies(2)
    timed_burns(c, fail_on={"E:"})
    seen = []
    c.set_publisher(lambda s: seen.append(copy.deepcopy(s["burn"])) if s["burn"] and s["burn"].get("burners") else None)
    burn_two(c)
    wait_for(c, lambda s: s["phase"] == "burn_failed")
    checking = [b for b in seen if any(x["drive"] == "D:" and x["step"] == "verify" for x in b["burners"])]
    assert checking and all(b["step"] == "verify" and b["drive"] == "D:" for b in checking)
    c.dismiss()


def test_cancelling_a_burn_goes_back_to_editing(tmp_path):
    c, _, lib = make(tmp_path)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    c.start_burn()
    wait_for(c, lambda s: s["burn"] and s["burn"]["step"] == "burn")
    assert c.cancel_burn()["ok"]
    snap = wait_for(c, lambda s: s["phase"] == "idle")
    assert "can’t be used" in snap["notice"]["text"]
    assert lib.is_empty()


def test_too_much_music_is_refused(tmp_path):
    c, _, _ = make(tmp_path)
    for i in range(20):
        c.add_link(f"{YT}long{i}")
    snap = wait_for(c, lambda s: len(s["disc"]["tracks"]) == 20 and all_ready(s), timeout=40)
    assert snap["capacity"]["over"]
    assert not c.start_burn()["ok"]
    c.set_mode("mp3")
    assert not c.snapshot()["capacity"]["over"]


def test_a_burn_started_before_the_links_are_read_still_has_to_fit(tmp_path):
    c, _, lib = make(tmp_path)
    reading = hold(c._engines.resolver, "resolve")
    for i in range(25):
        c.add_link(f"{YT}song{i:03d}")
    assert c.start_burn()["step"] == "burning"  # no lengths yet, so nothing counts against the disc
    reading.set()
    snap = wait_for(c, lambda s: s["phase"] == "idle", timeout=60)
    assert snap["capacity"]["over"]
    assert "nothing was burned" in snap["notice"]["text"]
    assert c._engines.burner.last_burn == []
    assert lib.is_empty()


def test_skipping_the_broken_tracks_never_burns_an_empty_disc(tmp_path):
    c, _, lib = make(tmp_path)
    c.add_link(YT + "private1")
    wait_for(c, lambda s: statuses(s) == ["error"])
    reading = hold(c._engines.resolver, "resolve")
    c.add_link(YT + "flaky1")  # still being read when Burn is pressed; then its download fails
    assert c.start_burn(skip_failed=True)["step"] == "burning"
    reading.set()
    snap = wait_for(c, lambda s: s["phase"] == "download_problems")
    assert statuses(snap) == ["error", "error"]
    assert c._engines.burner.last_burn == []
    assert lib.is_empty()


@needs_ffmpeg
def test_a_library_track_whose_length_arrives_after_burn_is_pressed_still_gets_burnt(tmp_path):
    c, _, lib = make(tmp_path)
    lib.add("Old disc", "audio", [{"url": YT + "oldsong", "title": "Old song", "artist": "", "duration": 0,
                                   "color": 0, "key": "oldsong", "source": "youtube"}], 0)
    reading = hold(c._engines.resolver, "resolve")
    c.open_disc(lib.summaries()[0]["id"])
    assert statuses(c.snapshot()) == ["resolving"]
    assert c.start_burn()["step"] == "burning"
    reading.set()  # the length comes in once the burn is already waiting for downloads
    snap = wait_for(c, done)
    assert snap["done"]["count"] == 1


@needs_ffmpeg
def test_closing_mid_burn_warns_first_and_closing_again_stops_the_burn(tmp_path):
    c, _, lib = make(tmp_path)
    c._engines.burner._pace = 1.0  # a burn that takes long enough to try closing during it
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    c.start_burn()
    wait_for(c, lambda s: s["burn"] and s["burn"]["step"] == "burn")
    assert c.request_close() is False  # kept open
    snap = c.snapshot()
    assert snap["phase"] == "burning"
    assert "close BurnIT again" in snap["notice"]["text"]
    assert c.request_close() is True  # asked again: it closes, and the burn stops
    c.wait_for_burn(10)
    assert c.snapshot()["phase"] == "idle"
    assert lib.is_empty()


def test_closing_when_nothing_is_burning_just_closes(tmp_path):
    c, _, _ = make(tmp_path)
    assert c.request_close() is True


def test_the_drives_are_not_checked_while_the_window_is_hidden(tmp_path):
    c, _, _ = make(tmp_path)
    burner = c._engines.burner
    checks = []
    real = burner.drives
    burner.drives = lambda: checks.append(1) or real()
    c.set_visible(False)
    poller = threading.Thread(target=c._poll_drives, args=(0.01,), daemon=True)
    poller.start()
    time.sleep(0.2)
    assert checks == []
    c.set_visible(True)  # shown again: checked straight away, then as usual
    time.sleep(0.2)
    assert len(checks) > 2
    c.shutdown()
    poller.join(2)
    assert not poller.is_alive()


def test_first_launch_runs_setup(tmp_path):
    c, settings, _ = make(tmp_path, setup_done=False)
    assert c.snapshot()["phase"] == "setup"
    snap = wait_for(c, lambda s: s["setup_complete"])
    assert all(t["status"] == "ready" for t in snap["tools"])
    assert settings.get("setup_done") is True
    c.finish_setup()
    assert c.snapshot()["phase"] == "idle"


def test_reopening_a_library_disc_downloads_nothing_until_you_burn(tmp_path):
    c, _, lib = make(tmp_path)
    seed_library(lib)
    first = lib.summaries()[0]
    assert c.open_disc(first["id"])["ok"]
    time.sleep(0.3)
    snap = c.snapshot()
    assert snap["disc"]["name"] == first["name"]
    assert len(snap["disc"]["tracks"]) == first["count"]
    assert set(statuses(snap)) == {"saved"}  # nothing downloading
    assert snap["capacity"]["count"] == first["count"]  # but it still knows how much fits
    assert c.start_burn()["step"] == "burning"  # burning is what fetches them
    wait_for(c, done, timeout=40)


@needs_ffmpeg
def test_removing_a_downloaded_track_deletes_its_audio_unless_still_used(tmp_path):
    c, _, lib = make(tmp_path)
    for vid in ("aaa", "bbb", "ccc"):
        c.add_link(YT + vid)
    wait_for(c, lambda s: all(t["has_audio"] for t in s["disc"]["tracks"]))
    lib.add("Old mix", "audio", [{"key": "ccc", "title": "C", "duration": 60.0}], 62.0)
    ids = {t["key"]: t["id"] for t in c.snapshot()["disc"]["tracks"]}

    assert c.remove_track(ids["aaa"])["ok"]
    assert not c._cache.has("aaa")  # downloaded, removed: gone
    assert c.remove_track(ids["ccc"])["ok"]
    assert c._cache.has("ccc")  # a disc in the library still uses it
    assert c._cache.has("bbb")
    assert [t["has_audio"] for t in c.snapshot()["disc"]["tracks"]] == [True]


def tone(path, seconds, title="", artist=""):
    """A short music file made with ffmpeg, tagged if asked."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = [*(["-metadata", f"title={title}"] if title else []), *(["-metadata", f"artist={artist}"] if artist else [])]
    FFMPEG.run(["-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", *tags, str(path)])
    return path


@needs_ffmpeg
def test_music_files_from_this_computer_are_read_and_copied_in(tmp_path):
    c, _, lib = make(tmp_path)
    music = tmp_path / "music"
    tone(music / "01 - Tagged.mp3", 3, title="Sunrise", artist="The Tones")
    tone(music / "02 untagged_song.wav", 2)
    tone(music / "sub" / "10 deep.flac", 2)
    tone(music / "sub" / "9 shallow.flac", 1)  # folders are taken in name order: 9 before 10
    (music / "._01 - Tagged.mp3").write_bytes(b"macOS leaves these on USB sticks")
    (music / "cover.jpg").write_bytes(b"not music")
    notes = tmp_path / "notes.txt"
    notes.write_text("not music either")

    result = c.add_files([str(music), str(notes), "relative/path.mp3"])
    assert result["ok"] and result["added"] == 4
    assert "notes.txt" in c.snapshot()["notice"]["text"]
    snap = wait_for(c, all_ready)
    tracks = snap["disc"]["tracks"]
    assert [t["title"] for t in tracks] == ["Sunrise", "untagged song", "9 shallow", "10 deep"]
    assert tracks[0]["artist"] == "The Tones"
    assert [round(t["duration"]) for t in tracks] == [3, 2, 1, 2]
    assert all(t["source"] == "file" and t["has_audio"] and not t["can_open"] for t in tracks)
    assert all(c._cache.has(t["key"]) for t in tracks)

    again = c.add_files([str(music / "02 untagged_song.wav")])
    assert not again["ok"] and "already on this disc" in again["message"]
    assert not c.add_files([str(notes)])["ok"]
    assert not c.find_another(tracks[0]["id"])["ok"]

    # The copies are what get burnt: the originals can go.
    (music / "01 - Tagged.mp3").unlink()
    assert c.start_burn()["step"] == "burning"
    wait_for(c, done)
    saved = lib.get(lib.summaries()[0]["id"])["tracks"]
    assert saved[1]["source"] == "file" and saved[1]["path"] == str(music / "02 untagged_song.wav")


@needs_ffmpeg
def test_a_library_disc_made_of_files_copies_them_in_again_or_says_one_has_gone(tmp_path):
    c, _, lib = make(tmp_path, keep_audio=False)
    kept = tone(tmp_path / "kept.wav", 2)
    moved = tone(tmp_path / "moved.wav", 2)
    c.add_files([str(kept), str(moved)])
    wait_for(c, all_ready)
    c.start_burn()
    wait_for(c, done)
    assert statuses(c.snapshot()) == ["saved", "saved"]  # the copies went after the burn
    moved.rename(tmp_path / "elsewhere.wav")

    c.dismiss()
    assert c.open_disc(lib.summaries()[0]["id"])["ok"]
    tracks = c.snapshot()["disc"]["tracks"]
    assert [t["status"] for t in tracks] == ["saved", "error"]
    assert tracks[1]["error_kind"] == "missing" and "moved.wav" in tracks[1]["error"]

    (tmp_path / "elsewhere.wav").rename(moved)  # put back
    assert c.retry_track(tracks[1]["id"])["ok"]
    wait_for(c, lambda s: statuses(s) == ["saved", "ready"])
    assert c.start_burn()["step"] in ("burning", "no_disc")
    snap = wait_for(c, lambda s: all(t["has_audio"] for t in s["disc"]["tracks"]))
    assert all(t["status"] == "ready" for t in snap["disc"]["tracks"])


def raw_cd_audio(*parts):
    """Raw CD audio for a .bin: (seconds, sample value) stretches, 0 being silence."""
    return b"".join(value.to_bytes(2, "little", signed=True) * int(seconds * 75 * SECTOR // 2) for seconds, value in parts)


@needs_ffmpeg
def test_a_disc_image_brings_in_its_songs_with_their_names(tmp_path):
    c, _, lib = make(tmp_path, keep_audio=False)
    rip = tmp_path / "rip"
    rip.mkdir()
    (rip / "Live.bin").write_bytes(raw_cd_audio((3, 900), (2, 0), (2, -900)))
    (rip / "Live.cue").write_text('PERFORMER "Ada"\nTITLE "Live at Home"\nFILE "Live.bin" BINARY\n'
                                  '  TRACK 01 AUDIO\n    TITLE "Hello"\n    INDEX 01 00:00:00\n'
                                  '  TRACK 02 AUDIO\n    TITLE "Goodbye"\n    PERFORMER "Bo"\n'
                                  '    INDEX 00 00:03:00\n    INDEX 01 00:05:00\n')
    result = c.add_files([str(rip)])  # the folder: its .bin isn't a song of its own
    assert result["ok"] and result["added"] == 2
    snap = wait_for(c, all_ready)
    assert snap["disc"]["name"] == "Live at Home"
    tracks = snap["disc"]["tracks"]
    assert [(t["title"], t["artist"]) for t in tracks] == [("Hello", "Ada"), ("Goodbye", "Bo")]
    assert [round(t["duration"]) for t in tracks] == [3, 2]
    assert all(t["source"] == "file" and c._cache.has(t["key"]) for t in tracks)
    assert tracks[0]["key"] != tracks[1]["key"]
    assert not c.add_files([str(rip / "Live.cue")])["ok"]  # already on this disc

    c.start_burn()
    wait_for(c, done)
    saved = lib.get(lib.summaries()[0]["id"])["tracks"]
    assert [(t["path"], t["disc_track"]) for t in saved] == [(str(rip / "Live.cue"), 1), (str(rip / "Live.cue"), 2)]

    c.dismiss()  # from the library, with the copies gone: cut out of the image again
    assert c.open_disc(lib.summaries()[0]["id"])["ok"]
    assert statuses(c.snapshot()) == ["saved", "saved"]
    c.start_burn()
    snap = wait_for(c, lambda s: s["phase"] == "done" or all(t["has_audio"] for t in s["disc"]["tracks"]))
    assert [round(t["duration"]) for t in snap["disc"]["tracks"]] == [3, 2]


@needs_ffmpeg
def test_a_cue_sheet_of_music_files_cuts_them_into_its_tracks(tmp_path):
    c, _, _ = make(tmp_path)
    rip = tmp_path / "rip"
    tone(rip / "whole.wav", 5)
    (rip / "whole.cue").write_text('FILE "whole.wav" WAVE\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n'
                                   'TRACK 02 AUDIO\nINDEX 01 00:02:00\n')
    assert c.add_files([str(rip)])["added"] == 2  # not whole.wav a third time
    snap = wait_for(c, all_ready)
    assert [t["title"] for t in snap["disc"]["tracks"]] == ["Track 1", "Track 2"]
    assert [round(t["duration"]) for t in snap["disc"]["tracks"]] == [2, 3]
    assert snap["disc"]["name"] == "Untitled mix"  # the sheet has no title


def test_a_disc_image_with_data_on_it_says_what_was_left_out(tmp_path):
    c, _, _ = make(tmp_path)
    (tmp_path / "game.bin").write_bytes(raw_cd_audio((1, 0), (1, 500)))
    (tmp_path / "game.cue").write_text('FILE "game.bin" BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00\n'
                                       'TRACK 02 AUDIO\nINDEX 01 00:01:00\n')
    (tmp_path / "data.cue").write_text('FILE "game.bin" BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00\n')
    (tmp_path / "broken.cue").write_text('FILE "gone.bin" BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n')
    result = c.add_files([str(tmp_path / "game.cue")])
    assert result["added"] == 1
    assert "data track" in c.snapshot()["notice"]["text"]
    refused = c.add_files([str(tmp_path / "data.cue"), str(tmp_path / "broken.cue")])
    assert not refused["ok"]
    assert "only data" in refused["message"] and "gone.bin" in refused["message"]


@needs_ffmpeg
def test_a_file_with_no_music_in_it_is_a_problem_to_fix(tmp_path):
    c, _, _ = make(tmp_path)
    broken = tmp_path / "broken.mp3"
    broken.write_bytes(b"this is not an mp3")
    assert c.add_files([str(broken)])["ok"]
    snap = wait_for(c, lambda s: statuses(s) == ["error"])
    track = snap["disc"]["tracks"][0]
    assert track["error_kind"] == "file" and "broken.mp3" in track["error"]
    tone(broken, 1)  # replaced with a real song
    assert c.retry_track(track["id"])["ok"]
    wait_for(c, all_ready)


@needs_ffmpeg
def test_a_file_whose_header_gets_its_length_wrong_is_measured_once_copied(tmp_path):
    c, _, _ = make(tmp_path)
    song = tone(tmp_path / "vbr.wav", 3)
    real_probe = c._ffmpeg.probe
    # The original's header is wrong, as a VBR MP3's without its index can be; the FLAC copy's isn't.
    c._ffmpeg.probe = lambda path: {**real_probe(path), "duration": 1.0} if path == song else real_probe(path)
    c.add_files([str(song)])
    snap = wait_for(c, all_ready)
    assert round(snap["disc"]["tracks"][0]["duration"]) == 3  # what fits goes by the copy's real length


@needs_ffmpeg
def test_a_burn_that_cannot_be_saved_to_the_library_still_finishes(tmp_path):
    c, _, lib = make(tmp_path, keep_audio=False)
    c.add_link(YT + "one")
    wait_for(c, all_ready)

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    lib.put = full
    c.start_burn()
    snap = wait_for(c, done)
    assert "couldn’t save it to your library" in snap["notice"]["text"]
    assert statuses(snap) == ["ready"]  # its audio is kept for another go


def test_an_unexpected_error_never_leaves_the_burn_stuck(tmp_path):
    c, _, _ = make(tmp_path)
    c.add_link(YT + "one")
    wait_for(c, all_ready)

    def broken(name):
        raise OSError(13, "Permission denied")

    c._cache.scratch_dir = broken
    c.start_burn()
    snap = wait_for(c, lambda s: s["phase"] == "burn_failed")
    assert snap["failure"]["before_burn"] and "Permission denied" in snap["failure"]["message"]


@needs_ffmpeg
def test_not_keeping_audio_still_keeps_copies_of_files_that_have_gone(tmp_path):
    c, _, _ = make(tmp_path, keep_audio=False)
    stays, goes = tone(tmp_path / "stays.wav", 1), tone(tmp_path / "usb" / "goes.wav", 1)
    c.add_files([str(stays), str(goes)])
    wait_for(c, all_ready)
    goes.unlink()  # the USB stick was taken out
    c.start_burn()
    snap = wait_for(c, done)
    assert statuses(snap) == ["saved", "ready"]  # the copy of the gone file is all there is now


@needs_ffmpeg
def test_removing_a_track_while_its_folder_is_being_saved_keeps_its_audio(tmp_path):
    c, _, _ = make(tmp_path)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    track = c.snapshot()["disc"]["tracks"][0]
    release = hold(c._ffmpeg, "to_cd_audio")
    c.export_folder(str(tmp_path / "out"))
    time.sleep(0.2)
    c.remove_track(track["id"])
    assert c._cache.has("one")  # the folder still needs it
    release.set()
    wait_for(c, lambda s: s["notice"] and "Saved 1 track" in s["notice"]["text"])


@needs_ffmpeg
def test_a_disc_saves_as_a_cue_and_bin_image(tmp_path):
    c, _, _ = make(tmp_path)
    c.add_link(YT + "one")
    c.add_link(YT + "two")
    wait_for(c, all_ready)
    snap = c.snapshot()
    name, tracks = snap["disc"]["name"], snap["disc"]["tracks"]
    assert c.image_name() == {"ok": True, "file_name": name + ".cue"}
    out = tmp_path / "out"
    out.mkdir()
    assert c.export_image(str(out / 'Our "mix".cue'))["ok"]  # the names go in quotes in the .cue, so no quotes
    wait_for(c, lambda s: s["notice"] and "Saved a disc image of 2 tracks" in s["notice"]["text"], timeout=30)
    assert sorted(p.name for p in out.iterdir()) == ["Our mix.bin", "Our mix.cue"]
    data = (out / "Our mix.bin").read_bytes()
    assert len(data) % SECTOR == 0
    lines = (out / "Our mix.cue").read_bytes().decode("ascii").split("\r\n")  # CUE sheets end lines the DOS way
    assert lines[:3] == [f'TITLE "{name}"', f'PERFORMER "{disc_performer([t["artist"] for t in tracks])}"',
                         'FILE "Our mix.bin" BINARY']
    assert lines.count("  TRACK 01 AUDIO") == lines.count("  TRACK 02 AUDIO") == 1
    assert f'    TITLE "{tracks[1]["title"]}"' in lines
    index = [line.split()[1:] for line in lines if line.strip().startswith("INDEX")]
    at = {(n, m): mm * 60 * 75 + ss * 75 + ff
          for (n, (m, t)) in zip((1, 2, 2), index) for mm, ss, ff in [map(int, t.split(":"))]}
    assert at[(1, "01")] == 0
    first = at[(2, "00")]  # the first track runs to where the gap starts: at least 4 seconds of it
    assert 4 * 75 <= first <= 4.2 * 75
    assert at[(2, "01")] == first + 150  # then 2 seconds of silence
    assert data[first * SECTOR:(first + 150) * SECTOR] == bytes(150 * SECTOR)
    assert 4 * 75 <= len(data) // SECTOR - at[(2, "01")] <= 4.2 * 75  # and the second track to the end
    assert not c._exporting

    # Another program's .bin with the name picked, which the save dialog didn't ask about, stays.
    (out / "Game.bin").write_bytes(b"precious")
    assert c.export_image(str(out / "Game.cue"))["message"] == \
        "There’s already a file called “Game.bin” there. Pick another name."
    assert (out / "Game.bin").read_bytes() == b"precious"
    assert c.export_image(str(out / "Our mix.cue"))["ok"]  # its own: the dialog asked about replacing it
    assert "already being saved" in c.export_image(str(out / "Again.cue"))["message"]  # one at a time
    wait_for(c, lambda s: not c._saving_image, timeout=30)
    assert sorted(p.name for p in out.iterdir()) == ["Game.bin", "Our mix.bin", "Our mix.cue"]  # no .part left


def test_a_disc_image_is_for_audio_cds_with_tracks_ready(tmp_path):
    c, _, _ = make(tmp_path)
    assert "No tracks are ready" in c.image_name()["message"]
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    assert not c.export_image(str(tmp_path / "gone" / "x.cue"))["ok"]  # no such folder
    c.set_mode("mp3")
    assert "audio CDs" in c.image_name()["message"]
    assert not c.export_image(str(tmp_path / "x.cue"))["ok"]
    assert not list(tmp_path.glob("x.*"))


def test_the_save_dialog_picks_where_the_image_goes(tmp_path):
    c, _, _ = make(tmp_path)
    api = Api(c)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    assert not api.export_image()["ok"]  # no window yet

    class Window:
        picked = None

        def create_file_dialog(self, kind, save_filename, file_types):
            import webview

            assert kind == webview.FileDialog.SAVE and save_filename.endswith(".cue")
            assert file_types == ("Disc image (*.cue)",)
            return self.picked

    window = Window()
    api._attach(window)
    assert api.export_image() == {"ok": False, "message": ""}  # closed without saving
    window.picked = str(tmp_path / "Mine")  # macOS hands back a path, without .cue if none was typed
    assert api.export_image()["ok"]
    wait_for(c, lambda s: s["notice"] and "Saved a disc image" in s["notice"]["text"], timeout=30)
    assert (tmp_path / "Mine.cue").exists() and (tmp_path / "Mine.bin").exists()
    c.set_mode("mp3")
    assert "audio CDs" in api.export_image()["message"]  # refused before any dialog opens


@needs_ffmpeg
def test_a_file_removed_and_added_again_mid_copy_still_copies(tmp_path):
    c, _, _ = make(tmp_path)
    song = tone(tmp_path / "long.wav", 20)
    c.add_files([str(song)])
    wait_for(c, lambda s: statuses(s) == ["downloading"], timeout=20)
    c.remove_track(c.snapshot()["disc"]["tracks"][0]["id"])
    c.add_files([str(song)])
    wait_for(c, all_ready, timeout=30)
    assert not list(c._cache.folder.glob("*.part"))


def test_files_are_not_added_mid_burn_or_when_there_is_no_music(tmp_path):
    c, _, _ = make(tmp_path)
    folder = tmp_path / "empty"
    folder.mkdir()
    refused = c.add_files([str(folder)], dropped=True)
    assert not refused["ok"] and "no music" in refused["message"]
    assert c.snapshot()["notice"]["text"] == refused["message"]  # a drop has nobody else to tell
    c._phase = "burning"
    assert not c.add_files([str(folder)])["ok"]


def iso_image(path, minutes, kind=b"CD001"):
    """A pretend .iso: an ISO 9660 header where one goes, the rest left empty (and sparse)."""
    with open(path, "wb") as f:
        f.seek(16 * 2048 + 1)
        f.write(kind)
        f.truncate(int(minutes * 60 * 75) * 2048)
    return path


def test_a_disc_image_is_burned_as_it_is(tmp_path):
    c, _, lib = make(tmp_path, verify=True)
    c.add_link(YT + "keep")
    wait_for(c, all_ready)
    iso = iso_image(tmp_path / "Installer.iso", 20)
    assert c.burn_image(str(iso)) == {"ok": True, "step": "burning"}
    snap = c.snapshot()
    assert snap["image"]["name"] == "Installer.iso" and snap["image"]["seconds"] == 20 * 60
    assert snap["burn"]["check"] is False  # BurnIT reads back music CDs only
    snap = wait_for(c, done)
    burner = c._engines.burner
    assert burner.last_mode == "iso" and burner.last_burn[0].path == iso
    d = snap["done"]
    assert (d["mode"], d["name"], d["count"], d["checked"]) == ("iso", "Installer.iso", 1, False)
    assert d["tracks"][0]["artist"] == "Disc image · 176 MB"
    assert d["unchecked"] == "BurnIT can only check music CDs."
    assert lib.summaries() == []  # not music: it isn't kept in the library
    assert "Disc image: " + str(iso).replace(str(Path.home()), "~") in c.burn_log()["text"]  # home is "~" in logs
    assert [t["key"] for t in snap["disc"]["tracks"]] == ["keep"]  # the disc being made is left alone

    assert c.burn_more(1) == {"ok": True, "step": "no_disc"}  # the same image again, on a new disc
    assert c.snapshot()["image"]["name"] == "Installer.iso"
    c.continue_burn()
    snap = wait_for(c, lambda s: done(s) and s["done"]["id"] != d["id"])
    assert snap["done"]["mode"] == "iso"
    c.dismiss()
    assert c.snapshot()["image"] is None
    c.start_burn()  # now the disc's music
    c.continue_burn()
    snap = wait_for(c, done)
    assert snap["done"]["mode"] == "audio" and burner.last_mode == "audio"


def test_only_a_cd_image_that_fits_is_burned(tmp_path):
    c, _, _ = make(tmp_path, demo_mini_disc=True)
    assert not c.burn_image("relative.iso")["ok"]
    assert not c.burn_image(str(tmp_path / "song.mp3"))["ok"]
    assert c.burn_image(str(tmp_path / "gone.iso"))["message"] == "BurnIT can’t find “gone.iso”."
    junk = tmp_path / "junk.iso"
    junk.write_bytes(b"not a disc image" * 4096)
    assert "isn’t a disc image BurnIT can burn" in c.burn_image(str(junk))["message"]
    udf = iso_image(tmp_path / "udf.iso", 1, kind=b"BEA01")
    huge = iso_image(tmp_path / "dvd.iso", 100)
    assert "more than any CD holds" in c.burn_image(str(huge))["message"]
    long = iso_image(tmp_path / "long.iso", 30)
    assert c.burn_image(str(long))["step"] == "too_small"  # the blank disc in is a 21-minute mini
    snap = c.snapshot()
    assert "holds 185 MB" in snap["notice"]["text"] and snap["image"] is None and snap["phase"] == "idle"
    assert c.burn_image(str(udf))["step"] == "burning"
    wait_for(c, done)


def test_a_disc_image_that_fails_can_be_tried_again(tmp_path):
    c, settings, _ = make(tmp_path, demo_fail_burn=True, auto_start=False)
    iso = iso_image(tmp_path / "Rescue.iso", 10)
    api = Api(c)
    assert api.burn_image()["message"] == "The file picker isn’t available here."

    class Window:
        def create_file_dialog(self, kind, allow_multiple, file_types):
            assert not allow_multiple and file_types == ("Disc image (*.iso)",)
            return (str(iso),)

    api._attach(Window())
    assert api.burn_image()["step"] == "burning"
    snap = wait_for(c, lambda s: s["phase"] == "burn_failed")
    assert snap["image"]["name"] == "Rescue.iso" and snap["failure"]["track_number"] == 1
    settings.set("demo_fail_burn", False)
    assert c.retry_burn("8")["step"] == "no_disc"  # the spoilt disc is still in
    c.continue_burn()
    snap = wait_for(c, done)
    assert snap["done"]["mode"] == "iso" and snap["done"]["speed"] == "8"


def test_the_done_screen_saves_its_cover_and_prints_a_case_insert(tmp_path, monkeypatch):
    from burnit import controller as controller_module
    from test_insert import data_url, png_bytes  # (pytest puts this folder on the path)

    c, _, _ = make(tmp_path)
    assert not c.cover_name()["ok"]  # nothing burned yet
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    c.rename_disc("Mum’s <birthday>")
    c.start_burn()
    wait_for(c, done)
    cover = data_url(png_bytes())

    api = Api(c)

    class Window:
        def create_file_dialog(self, kind, save_filename, file_types):
            assert save_filename == "Mum’s birthday cover.png" and file_types == ("PNG image (*.png)",)
            return str(tmp_path / "out" / "front")

    (tmp_path / "out").mkdir()
    api._attach(Window())
    assert api.save_cover(cover) == {"ok": True}
    assert (tmp_path / "out" / "front.png").read_bytes() == png_bytes()  # .png added
    assert "already a file called “front.png”" in api.save_cover(cover)["message"]  # which the dialog didn't ask about
    assert c.save_cover(str(tmp_path / "x.png"), "data:image/png;base64,R0lGODlh")["message"] == \
        "The cover didn’t come through. Try once more."
    assert not c.save_cover("relative.png", cover)["ok"]

    opened = []
    monkeypatch.setattr(controller_module.webbrowser, "open", lambda url: opened.append(url) or True)
    assert api.print_insert(cover) == {"ok": True}
    page = tmp_path / "inserts" / "Mum’s birthday.html"
    assert opened == [page.as_uri()]
    text = page.read_text(encoding="utf-8")
    assert "Mum’s &lt;birthday&gt;" in text and "<birthday>" not in text
    assert "Print it at actual size" in c.snapshot()["notice"]["text"]
    monkeypatch.setattr(controller_module.webbrowser, "open", lambda url: False)
    assert "inserts/Mum’s birthday.html" in c.print_insert(cover)["message"]
    assert not api.print_insert(12345)["ok"]

    c.dismiss()
    iso = iso_image(tmp_path / "data.iso", 1)
    c.burn_image(str(iso))
    c.continue_burn()
    wait_for(c, done)
    assert not c.cover_name()["ok"] and not c.print_insert(cover)["ok"]  # a disc image has no cover


def test_a_disc_can_be_saved_for_later_and_burned_later(tmp_path):
    c, _, lib = make(tmp_path, auto_start=False, verify=False)
    assert c.save_disc() == {"ok": False, "message": "Add some tracks first."}
    c.add_link(YT + "one")
    c.add_link(YT + "two")
    c.add_link(YT + "private1")
    wait_for(c, lambda s: statuses(s).count("ready") == 2 and "error" in statuses(s))
    c.rename_disc("Road trip")
    assert Api(c).save_disc() == {"ok": True}
    [entry] = lib.summaries()
    assert (entry["name"], entry["count"], entry["burned_at"]) == ("Road trip", 2, "") and entry["saved_at"]
    assert entry["id"] == c.snapshot()["disc"]["id"]
    assert c.snapshot()["notice"]["text"] == \
        "Saved “Road trip” to your library, to burn later. Left out 1 track with a problem."
    c.add_link(YT + "three")
    wait_for(c, lambda s: statuses(s).count("ready") == 3)
    assert c.save_disc()["ok"]  # saved again: the same disc, now with three songs
    assert [(e["id"], e["count"]) for e in lib.summaries()] == [(entry["id"], 3)]
    assert c.snapshot()["notice"]["text"].startswith("Updated “Road trip” in your library.")

    c.new_disc()  # another day
    assert c.open_disc(entry["id"])["ok"]
    snap = c.snapshot()
    assert (snap["disc"]["id"], snap["disc"]["name"], len(snap["disc"]["tracks"])) == (entry["id"], "Road trip", 3)
    assert c.start_burn()["step"] == "burning"
    snap = wait_for(c, done)
    [burned] = lib.summaries()  # the one saved for later is now the disc burned
    assert burned["id"] == entry["id"] == snap["done"]["id"] and burned["burned_at"] and not burned["saved_at"]

    # Burned again, it's another disc on the shelf; saved after that, it's a new one for later
    c.dismiss()
    assert c.start_burn()["step"] == "no_disc"
    c.continue_burn()
    second = wait_for(c, done)["done"]["id"]
    assert second != entry["id"] and [e["id"] for e in lib.summaries()] == [second, entry["id"]]
    assert c.save_disc()["ok"]
    assert [bool(e["burned_at"]) for e in lib.summaries()] == [False, True, True]
    assert c.snapshot()["notice"]["text"] == "Saved “Road trip” to your library, to burn later."


def test_the_burn_screen_saves_a_cover_and_prints_an_insert_before_burning(tmp_path, monkeypatch):
    from burnit import controller as controller_module
    from test_insert import data_url, png_bytes

    c, _, _ = make(tmp_path)
    cover, api = data_url(png_bytes()), Api(c)
    assert api.print_insert(cover, "disc")["message"] == "Add some tracks first, to print an insert for them."
    assert api.save_cover(cover, "nonsense") == {"ok": False, "message": "BurnIT doesn’t know which disc that cover is for."}
    release = hold(c._engines.resolver, "resolve")
    c.add_link(YT + "one")
    assert c.cover_name("disc")["message"] == "Wait until every song’s name and length have been read."
    release.set()
    wait_for(c, all_ready)
    c.rename_disc("For the car")

    class Window:
        def create_file_dialog(self, kind, save_filename, file_types):
            return str(tmp_path / save_filename)

    api._attach(Window())
    assert api.save_cover(cover, "disc") == {"ok": True}
    assert (tmp_path / "For the car cover.png").read_bytes() == png_bytes()
    opened = []
    monkeypatch.setattr(controller_module.webbrowser, "open", lambda url: opened.append(url) or True)
    assert api.print_insert(cover, "disc") == {"ok": True}
    page = tmp_path / "inserts" / "For the car.html"
    assert opened == [page.as_uri()]
    title = c.snapshot()["disc"]["tracks"][0]["title"]
    assert html.escape(title) in page.read_text(encoding="utf-8")
    assert not c.cover_name()["ok"]  # the Done screen's: nothing's burned yet


def test_the_file_picker_adds_only_what_was_picked(tmp_path):
    c, _, _ = make(tmp_path)
    api = Api(c)
    assert not api.choose_files()["ok"]  # no window yet

    class Window:
        picked = None

        def create_file_dialog(self, kind, allow_multiple, file_types):
            assert allow_multiple and file_types[0].startswith("Music files and disc images (") and "*.cue" in file_types[0]
            return self.picked

    window = Window()
    api._attach(window)
    assert api.choose_files() == {"ok": True, "added": 0}  # cancelled
    window.picked = (str(tmp_path / "x.txt"),)
    assert not api.choose_files()["ok"]


def test_library_discs_can_be_renamed_and_removed(tmp_path):
    c, _, lib = make(tmp_path)
    seed_library(lib)
    first, last = lib.summaries()[0], lib.summaries()[-1]

    assert c.rename_library_disc(first["id"], "  Car   mix ")["name"] == "Car mix"
    assert not c.rename_library_disc(first["id"], "   ")["ok"]  # a disc needs a name
    assert not c.rename_library_disc("nope", "Anything")["ok"]
    assert c.snapshot()["library"][0]["name"] == "Car mix"

    assert c.remove_library_disc(last["id"])["ok"]
    assert "Removed" in c.snapshot()["notice"]["text"]
    assert not c.remove_library_disc(last["id"])["ok"]  # already gone
    assert not c.open_disc(last["id"])["ok"]

    again = Library(tmp_path / "library.json")  # both changes are saved
    assert [e["name"] for e in again.summaries()][0] == "Car mix"
    assert last["id"] not in [e["id"] for e in again.summaries()]
    assert len(again.summaries()) == 3


class Awake:
    """Stands in for KeepAwake, noting whether sleep is being held off."""

    held = False

    def start(self):
        self.held = True

    def stop(self):
        self.held = False


@needs_ffmpeg
def test_the_computer_is_kept_awake_for_the_whole_burn(tmp_path):
    c, _, _ = make(tmp_path)
    c._awake = awake = Awake()
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    assert not awake.held
    c.start_burn()
    wait_for(c, lambda s: s["burn"] and s["burn"]["step"] == "burn")
    assert awake.held
    wait_for(c, done)
    wait_for(c, lambda s: not awake.held, timeout=5)


@needs_ffmpeg
def test_a_reopened_disc_uses_audio_it_already_has(tmp_path):
    c, _, lib = make(tmp_path)
    c.add_link(YT + "kept1")
    wait_for(c, all_ready)
    c.start_burn()
    wait_for(c, done)
    c.new_disc()
    c.open_disc(lib.summaries()[0]["id"])
    snap = c.snapshot()
    assert statuses(snap) == ["ready"] and snap["disc"]["tracks"][0]["has_audio"]
    assert snap["library"][0]["tracks"][0]["has_audio"]


@needs_ffmpeg
def test_edit_disc_reads_the_cd_and_copies_its_tracks(tmp_path):
    c, _, lib = make(tmp_path, blank=False)  # the demo drive has a music CD in it
    result = c.edit_disc()
    assert result["ok"] and result["tracks"] == 5
    snap = c.snapshot()
    assert all(t["source"] == "disc" for t in snap["disc"]["tracks"])
    assert snap["disc"]["origin"]["drive"] == "D:"
    snap = wait_for(c, all_ready)
    assert all(t["has_audio"] for t in snap["disc"]["tracks"])

    # Edit: drop a track, rename one, add a new song, then burn onto a blank disc.
    tracks = snap["disc"]["tracks"]
    c.remove_track(tracks[0]["id"])
    assert c.rename_track(tracks[1]["id"], "  Our   song ")["title"] == "Our song"
    c.add_link(YT + "newone")
    wait_for(c, lambda s: len(s["disc"]["tracks"]) == 5 and all_ready(s))
    assert c.start_burn()["step"] == "no_disc"  # the old CD is still in
    c.continue_burn()
    snap = wait_for(c, done)
    assert snap["done"]["count"] == 5
    assert "Our song" in [t["title"] for t in snap["done"]["tracks"]]


@needs_ffmpeg
def test_editing_a_disc_you_burnt_finds_its_names_in_the_library(tmp_path):
    c, _, _ = make(tmp_path)
    for code in ("one", "two"):
        c.add_link(YT + code)
    wait_for(c, all_ready)
    c.rename_disc("Car mix")
    c.start_burn()
    titles = [t["title"] for t in wait_for(c, done)["done"]["tracks"]]
    c.dismiss()
    result = c.edit_disc()  # the disc just burnt is still in the drive
    assert result["matched"] == "Car mix"
    snap = c.snapshot()
    assert snap["disc"]["name"] == "Car mix"
    assert [t["title"] for t in snap["disc"]["tracks"]] == titles


def test_edit_disc_needs_music_in_the_drive(tmp_path):
    c, _, _ = make(tmp_path)  # blank disc
    assert "blank" in c.edit_disc()["message"]
    c2, _, _ = make(tmp_path / "b", blank=False, demo_no_disc=True)
    assert "Put the CD" in c2.edit_disc()["message"]


@needs_ffmpeg
def test_not_keeping_audio_clears_downloads_after_a_burn(tmp_path):
    c, _, _ = make(tmp_path, keep_audio=False)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    c.start_burn()
    wait_for(c, done)
    snap = c.snapshot()
    assert statuses(snap) == ["saved"]
    assert not snap["disc"]["tracks"][0]["has_audio"]


@needs_ffmpeg
def test_clearing_downloads_keeps_the_disc_you_are_working_on(tmp_path):
    c, _, _ = make(tmp_path)
    c.add_link(YT + "keepme")
    wait_for(c, all_ready)
    assert (tmp_path / "audio" / "keepme.webm").is_file()  # kept as the demo "sent" it: Opus, like YouTube
    for old in ("oldsong.flac", "oldsong2.m4a", "oldsong3.mp3"):
        (tmp_path / "audio" / old).write_bytes(b"x" * 2048)
    assert c.clear_cache()["ok"]
    assert not [p for p in (tmp_path / "audio").iterdir() if p.name.startswith("oldsong")]
    assert c.snapshot()["disc"]["tracks"][0]["has_audio"] and (tmp_path / "audio" / "keepme.webm").is_file()


def test_clearing_downloads_waits_for_the_ones_in_progress(tmp_path):
    c, _, _ = make(tmp_path)
    downloading = hold(c._engines.downloader, "download")
    c.add_link(YT + "busy1")
    wait_for(c, lambda s: statuses(s) == ["downloading"])
    work = tmp_path / "audio" / "work" / "in-use"
    work.mkdir(parents=True)  # stands in for the download's own folder
    result = c.clear_cache()
    assert result["ok"] is False and "downloading" in result["message"]
    assert work.is_dir()
    downloading.set()
    wait_for(c, all_ready)
    assert c.clear_cache()["ok"]


def test_youtube_pages_only_open_for_youtube_tracks(tmp_path):
    c, _, _ = make(tmp_path, blank=False)
    if FFMPEG.available:
        c.edit_disc()
        disc_track = c.snapshot()["disc"]["tracks"][0]
        assert not c.open_source(disc_track["id"])["ok"]
    assert not c.open_source("t-nope")["ok"]


def test_snapshot_is_plain_json(tmp_path):
    c, _, _ = make(tmp_path)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    snap = c.snapshot()
    json.dumps(snap)
    assert snap["app"] == "BurnIT" and snap["media"] == "/media/x"


def test_settings_are_checked_before_saving(tmp_path):
    c, settings, _ = make(tmp_path)
    assert c.save_setting("burn_speed", "8")["ok"]
    assert not c.save_setting("burn_speed", "99")["ok"]
    assert not c.save_setting("level_volume", "yes")["ok"]
    assert not c.save_setting("no_such_thing", True)["ok"]
    assert c.save_setting("burn_preview", False)["ok"]
    assert Settings(tmp_path / "settings.json").get("burn_speed") == "8"


def test_the_api_only_exposes_methods(tmp_path):
    c, _, _ = make(tmp_path)
    api = Api(c)
    public = [name for name in dir(api) if not name.startswith("_")]
    assert public and all(callable(getattr(api, name)) for name in public)
    assert api.start_burn("yes")["message"] == "Add some tracks first."  # odd values are coerced, never crash
    assert not api.save_setting("accent", {"evil": 1})["ok"]
    assert not api.move_track("t1", "not a number")["ok"]
    assert not api.rename_track("t1", None)["ok"]


def test_the_publisher_sends_only_the_latest_state():
    sent = []
    publisher = StatePublisher(sent.append, min_interval=0.05)
    for i in range(50):
        publisher.publish({"n": i})
    time.sleep(0.2)
    assert sent[-1] == {"n": 49}
    assert len(sent) <= 3


def picture(path, size="800x500", color="orange"):
    FFMPEG.run(["-y", "-f", "lavfi", "-i", f"color=c={color}:s={size}", "-frames:v", "1", str(path)])
    return path


@needs_ffmpeg
def test_songs_bring_their_pictures_for_the_cover(tmp_path):
    from test_engines import picture_size

    c, _, lib = make(tmp_path, auto_start=False, verify=False, keep_audio=False)
    c.add_link(YT + "one")  # a YouTube song: its thumbnail (the demo makes one up)
    snap = wait_for(c, lambda s: all_ready(s) and s["disc"]["tracks"][0]["art"])
    youtube = snap["disc"]["tracks"][0]["key"]
    assert picture_size(FFMPEG, c._cache.art(youtube)) == (720, 720)

    # Music files: their own artwork, else a picture of the album's cover beside them, else none
    (tmp_path / "tagged").mkdir()
    tagged = tmp_path / "tagged" / "song.mp3"
    FFMPEG.run(["-y", "-f", "lavfi", "-i", "sine=duration=2", "-i", str(picture(tmp_path / "art.png")), "-map", "0:a",
                "-map", "1:v", "-c:v", "mjpeg", "-disposition:v", "attached_pic", "-id3v2_version", "3", str(tagged)])
    (tmp_path / "album").mkdir()
    FFMPEG.synth(tmp_path / "album" / "song.flac", "album song", 2)
    picture(tmp_path / "album" / "Folder.JPG", color="blue")
    (tmp_path / "plain").mkdir()
    FFMPEG.synth(tmp_path / "plain" / "song.flac", "plain song", 2)
    c.add_files([str(tagged), str(tmp_path / "album" / "song.flac"), str(tmp_path / "plain" / "song.flac")])
    snap = wait_for(c, lambda s: len(s["disc"]["tracks"]) == 4 and all_ready(s) and not c._art_busy
                    and [t["art"] for t in s["disc"]["tracks"]] == [True, True, True, False])
    keys = [t["key"] for t in snap["disc"]["tracks"]]
    assert snap["disc"]["art"] == keys[:3]  # the cover: the songs with a picture

    # Burned, the songs' audio goes, but the library keeps their pictures for the disc's cover
    assert c.start_burn()["step"] == "burning"
    snap = wait_for(c, done)
    assert snap["done"]["art"] == keys[:3] and snap["library"][0]["art"] == keys[:3]
    assert not c._cache.has(youtube) and c._cache.art(youtube).is_file()
    stray = c._cache.art("strayvideo1")
    stray.write_bytes(b"a song no disc has any more")
    c.dismiss()
    c.new_disc()
    assert c.clear_cache()["ok"]
    assert not stray.exists() and all(c._cache.art(k).is_file() for k in keys[:3])
    again, _, _ = make(tmp_path)  # and BurnIT knows them when it next starts
    assert again.snapshot()["library"][0]["art"] == keys[:3]


@needs_ffmpeg
def test_a_disc_can_have_a_cover_of_your_own(tmp_path):
    from test_engines import picture_size

    c, _, lib = make(tmp_path, auto_start=False, verify=False)
    api = Api(c)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    assert api.choose_cover("nonsense") == {"ok": False, "message": "BurnIT doesn’t know which disc that cover is for."}
    assert api.choose_cover("done")["message"] == "There’s no finished disc to give a cover."
    assert not api.choose_cover("disc")["ok"]  # no window, so no file picker

    class Window:
        picked = None

        def create_file_dialog(self, kind, allow_multiple, file_types):
            assert file_types[0].startswith("Pictures (") and "*.png" in file_types[0]
            return self.picked

    window = Window()
    api._attach(window)
    assert api.choose_cover("disc") == {"ok": False, "message": ""}  # the picker was closed
    (tmp_path / "notes.txt").write_text("not a picture")
    window.picked = (str(tmp_path / "notes.txt"),)
    assert api.choose_cover("disc")["message"] == "BurnIT couldn’t read “notes.txt” as a picture. Try a JPEG or PNG."
    window.picked = (str(picture(tmp_path / "holiday.png")),)
    assert api.choose_cover("disc") == {"ok": True}
    snap = c.snapshot()
    disc_id, first = snap["disc"]["id"], snap["disc"]["cover"]
    assert first and picture_size(FFMPEG, c.cover_path(disc_id)) == (1200, 1200)  # cut square
    assert snap["notice"]["text"] == "Your picture is the disc’s cover now."
    assert api.choose_cover("disc")["ok"] and c.snapshot()["disc"]["cover"] != first  # so the window shows the new one

    # Saved for later, it keeps its cover, and has it when it's opened again
    assert c.save_disc()["ok"]
    assert lib.summaries()[0]["cover"] == c.snapshot()["disc"]["cover"]
    c.new_disc()
    assert c.snapshot()["disc"]["cover"] == ""
    assert c.open_disc(disc_id)["ok"] and c.snapshot()["disc"]["cover"] == lib.summaries()[0]["cover"]

    # Burned, the Done screen has it. Burned again, that's another disc on the shelf, with a copy of it
    assert c.start_burn()["step"] == "burning"
    snap = wait_for(c, done)
    assert (snap["done"]["id"], snap["done"]["cover"]) == (disc_id, snap["disc"]["cover"])
    c.dismiss()

    # Changed while it's being made again, the disc burned keeps its cover
    burned, kept = lib.get(disc_id)["cover"], c.cover_path(disc_id).read_bytes()
    window.picked = (str(picture(tmp_path / "beach.png", color="blue")),)
    assert api.choose_cover("disc")["ok"]
    assert c.snapshot()["disc"]["id"] != disc_id  # a disc of its own now
    assert lib.get(disc_id)["cover"] == burned and c.cover_path(disc_id).read_bytes() == kept
    assert c.start_burn()["step"] == "no_disc"
    c.continue_burn()
    second = wait_for(c, done)["done"]
    assert second["id"] != disc_id and second["cover"] and c.cover_path(second["id"]) is not None
    assert api.remove_cover("done") == {"ok": True}  # back to the songs' pictures
    assert c.cover_path(second["id"]) is None and "cover" not in lib.get(second["id"])
    assert c.snapshot()["notice"]["text"] == "The cover is made from the songs’ pictures again."
    assert c.cover_path(disc_id) is not None  # the first one keeps its own

    # A disc taken out of the library takes its cover with it, and a cover of no disc goes at the next start
    c.new_disc()
    assert c.remove_library_disc(disc_id)["ok"] and c.cover_path(disc_id) is None
    stray = tmp_path / "covers" / "abcdef1234.jpg"
    stray.write_bytes(b"the cover of a disc that was never kept")
    make(tmp_path)
    assert not stray.exists()


def test_the_window_is_never_left_showing_an_older_state(tmp_path):
    c, _, _ = make(tmp_path)
    sent = []
    c.set_publisher(sent.append)
    real, taken = c.snapshot, threading.Event()

    def slow():  # one thread's snapshot, taken first but slow to send
        snap = real()
        if threading.current_thread().name == "slow":
            taken.set()
            time.sleep(0.3)
        return snap

    c.snapshot = slow
    first = threading.Thread(target=c._changed, name="slow")
    first.start()
    taken.wait(5)
    c.rename_disc("Newer")  # taken after it
    first.join()
    assert sent[-1]["disc"]["name"] == "Newer"


def test_copies_asked_for_outlast_a_stop_for_download_problems(tmp_path):
    c, _, _ = make(tmp_path, auto_start=True, verify=False)
    c.add_link(YT + "aaa")
    wait_for(c, all_ready)
    release = hold(c._engines.downloader, "download")
    c.add_link(YT + "flakybbb")  # its first download fails
    wait_for(c, lambda s: len(s["disc"]["tracks"]) == 2 and s["disc"]["tracks"][1]["status"] in ("queued", "downloading"))
    assert c.set_copies(3)["ok"]
    assert c.start_burn()["step"] == "burning"  # Burn, while one is still downloading
    release.set()
    snap = wait_for(c, lambda s: s["phase"] == "download_problems" and s["run"] is None)
    assert snap["copies"] == 3
    assert c.start_burn(skip_failed=True)["step"] == "burning"  # "Burn without it"
    wait_for(c, waiting_for_copy(2))
    assert c.snapshot()["run"]["copies"] == 3
    c.stop_copies()
    assert wait_for(c, done)["done"]["wanted"] == 3


def test_a_wiped_cd_rw_too_small_for_the_next_copy_says_so(tmp_path):
    c, settings, _ = make(tmp_path, auto_start=False, verify=False)
    for v in ["aaa", "bbb", "ccc", "ddd", "eee", "fff", "ggg", "hhh"]:
        c.add_link(YT + v)
    snap = wait_for(c, lambda s: len(s["disc"]["tracks"]) == 8 and all_ready(s))
    assert snap["capacity"]["used"] > 21 * 60
    real = c._engines.burner.drives
    c._engines.burner.drives = lambda: [dataclasses.replace(d, rewritable=True) for d in real()]
    c.set_copies(2)
    assert c.start_burn()["step"] == "burning"
    wait_for(c, waiting_for_copy(2))
    settings.set("demo_mini_disc", True)  # copy 2 goes on a used 21-minute CD-RW: its size shows once it's wiped
    assert c.erase_and_burn()["step"] == "burning"
    snap = wait_for(c, lambda s: s["notice"] and "holds" in s["notice"]["text"])
    assert snap["notice"]["tone"] == "error"
    snap = wait_for(c, lambda s: s["phase"] == "no_disc" and s["run"] and s["run"]["waiting"])
    assert snap["run"]["burned"] == 1  # it waits for a bigger disc rather than burning too much onto it
    c.stop_copies()
    assert wait_for(c, done)["done"]["copies"] == 1


def test_burn_more_leaves_out_what_the_first_burn_left_out(tmp_path):
    c, _, _ = make(tmp_path, auto_start=True, verify=False)
    c.add_link(YT + "aaa")
    c.add_link(YT + "private1")
    wait_for(c, lambda s: len(s["disc"]["tracks"]) == 2 and s["disc"]["tracks"][1]["status"] == "error")
    assert c.start_burn(skip_failed=True)["step"] == "burning"
    first = wait_for(c, done)["done"]
    assert Api(c).burn_more(1)["step"] == "no_disc"  # "Burn 1 more" on the Done screen, not "Some songs need you"
    c._engines.burner.close_tray("D:")
    assert c.continue_burn()["step"] == "burning"
    snap = wait_for(c, lambda s: s["phase"] == "done" and s["done"] is not first)
    assert len(snap["done"]["tracks"]) == 1


def test_a_burn_ending_keeps_the_audio_a_disc_image_still_needs(tmp_path):
    gate = threading.Event()

    class SlowImage(Ffmpeg):
        def to_cd_audio(self, src, dest, fmt, gain=0.0, duration=0.0, cancel=None, **kw):
            if fmt == "raw" and dest.name == "track.raw":  # the disc image's conversion, not the burn's
                gate.wait(20)
            return super().to_cd_audio(src, dest, fmt, gain, duration, cancel=cancel, **kw)

    c, _, _ = make(tmp_path, auto_start=False, verify=False, keep_audio=False)
    c._ffmpeg = SlowImage()
    c.add_link(YT + "aaa")
    c.add_link(YT + "bbb")
    wait_for(c, all_ready)
    assert c.export_image(str(tmp_path / "mix.cue"))["ok"]  # saving a disc image...
    assert c.start_burn()["step"] == "burning"  # ...and burning meanwhile
    wait_for(c, done)
    gate.set()
    snap = wait_for(c, lambda s: s["notice"] and s["notice"]["text"].startswith(("Saved a disc image", "Couldn")), timeout=30)
    assert snap["notice"]["text"] == "Saved a disc image of 2 tracks, as “mix.cue” and “mix.bin”."


def test_the_publisher_sends_one_state_at_a_time_and_the_newest_last():
    shown, active, most = [], [0], [0]
    guard = threading.Lock()

    def push(snapshot):
        with guard:
            active[0] += 1
            most[0] = max(most[0], active[0])
        if snapshot["n"] == 1:
            time.sleep(0.3)  # the window busy (a file dialog open, say)
        shown.append(snapshot["n"])
        with guard:
            active[0] -= 1

    publisher = StatePublisher(push, min_interval=0.05)
    publisher.publish({"n": 1})
    time.sleep(0.1)
    publisher.publish({"n": 2})
    time.sleep(0.6)
    assert most[0] == 1 and shown == [1, 2]


@needs_ffmpeg
def test_a_picture_that_wont_read_leaves_a_burned_discs_cover_alone(tmp_path):
    c, _, lib = make(tmp_path, auto_start=False, verify=False)
    api = Api(c)

    class Window:
        picked = None

        def create_file_dialog(self, kind, allow_multiple, file_types):
            return self.picked

    window = Window()
    api._attach(window)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    window.picked = (str(picture(tmp_path / "holiday.png")),)
    assert api.choose_cover("disc")["ok"]
    assert c.start_burn()["step"] == "burning"
    burned = wait_for(c, done)["done"]["id"]
    kept = c.cover_path(burned).read_bytes()
    c.dismiss()
    c.new_disc()
    assert c.open_disc(burned)["ok"]
    cover = c.snapshot()["disc"]["cover"]

    (tmp_path / "notes.txt").write_text("not a picture")
    window.picked = (str(tmp_path / "notes.txt"),)
    assert not api.choose_cover("disc")["ok"]
    snap = c.snapshot()
    assert (snap["disc"]["id"], snap["disc"]["cover"]) == (burned, cover)  # nothing changed
    assert c.cover_path(burned).read_bytes() == kept and not list((tmp_path / "covers").glob("*.part.jpg"))

    # A picture that does read makes it a disc of its own, and the burned one keeps its cover
    window.picked = (str(picture(tmp_path / "beach.png", color="blue")),)
    assert api.choose_cover("disc")["ok"]
    snap = c.snapshot()
    assert snap["disc"]["id"] != burned and c.cover_path(snap["disc"]["id"]).read_bytes() != kept
    assert c.cover_path(burned).read_bytes() == kept and lib.get(burned)["cover"]


def test_a_new_disc_waits_for_the_copies_to_finish(tmp_path):
    c, _, lib = make(tmp_path, auto_start=False, verify=False)
    c.add_link(YT + "one")
    wait_for(c, all_ready)
    assert c.save_disc()["ok"]
    kept = lib.summaries()[0]["id"]
    c.set_copies(2)
    assert c.start_burn()["step"] == "burning"
    wait_for(c, waiting_for_copy(2))
    for refused in (c.new_disc(), c.open_disc(kept), c.edit_disc()):
        assert refused == {"ok": False, "message": "Wait for these copies to finish first."}
    c.stop_copies()
    wait_for(c, done)
    c.dismiss()
    assert c.new_disc()["ok"]


def test_file_names_never_name_a_windows_device():
    from burnit.controller import file_name

    assert [file_name(t) for t in ("Aux", "con.", "aux.mp3", "COM1", "Auxiliary", "01 Aux", "a/b: c?")] == [
        "Aux_", "con_", "aux_.mp3", "COM1_", "Auxiliary", "01 Aux", "a b c"]
