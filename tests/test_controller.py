"""Drives the controller through whole journeys with the demo engine running fast."""

import json
import threading
import time

import pytest

from burnit.api import Api
from burnit.audio import Ffmpeg
from burnit.cache import AudioCache
from burnit.controller import Controller
from burnit.engines.demo import demo_engines, seed_library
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
    assert settings.get("burn_speed") == "8"
    c.continue_burn()
    wait_for(c, done)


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
    (tmp_path / "audio" / "oldsong.flac").write_bytes(b"x" * 2048)
    assert c.clear_cache()["ok"]
    assert not (tmp_path / "audio" / "oldsong.flac").exists()
    assert c.snapshot()["disc"]["tracks"][0]["has_audio"]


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
