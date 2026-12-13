from burnit import capacity
from burnit.models import ERROR, READY, RESOLVING, Track


def track(i, seconds, status=READY):
    return Track(id=f"t{i}", url=f"u{i}", duration=seconds, status=status)


def test_audio_counts_a_gap_after_each_track():
    s = capacity.summarize([track(1, 200), track(2, 100)], "audio", 80)
    assert s["capacity"] == 4800
    assert s["used"] == 200 + 2 + 100 + 2
    assert s["slots"][1]["start"] == 202
    assert not s["over"]


def test_tracks_without_a_length_or_with_errors_take_no_space():
    s = capacity.summarize([track(1, 0, RESOLVING), track(2, 300, ERROR), track(3, 60)], "audio")
    assert s["count"] == 1
    assert s["used"] == 62
    assert s["waiting"] == 1 and s["failed"] == 1 and s["ready"] == 1


def test_over_capacity_marks_the_tracks_that_dont_fit():
    s = capacity.summarize([track(1, 4000), track(2, 900)], "audio", 80)
    assert s["over"]
    assert [slot["fits"] for slot in s["slots"]] == [True, False]


def test_74_minute_discs():
    assert capacity.summarize([], "audio", 74)["capacity"] == 74 * 60


def test_mp3_discs_have_no_gaps_and_hold_hours():
    s = capacity.summarize([track(1, 200), track(2, 100)], "mp3")
    assert s["used"] == 300
    assert s["capacity_mb"] == 700
    assert s["capacity"] > 5 * 3600 - 600  # about five hours at 320 kbps


def test_audio_cds_stop_at_99_tracks():
    s = capacity.summarize([track(i, 10) for i in range(100)], "audio")
    assert s["too_many"] and s["over"]
    assert s["slots"][98]["fits"] and not s["slots"][99]["fits"]


def test_the_blank_disc_in_the_drive_says_how_much_it_holds():
    tracks = [track(1, 4000), track(2, 900)]  # 81:44 with the gaps
    assert capacity.summarize(tracks, "audio", 80)["over"]
    ninety = capacity.summarize(tracks, "audio", 80, disc_seconds=404850 / 75)  # a 90-minute disc
    assert ninety["capacity"] == 5398 and not ninety["over"] and ninety["from_disc"]
    mini = capacity.summarize([track(1, 1500)], "audio", 80, disc_seconds=21 * 60)
    assert mini["over"] and mini["capacity"] == 1260
    assert not capacity.summarize(tracks, "audio", 80)["from_disc"]
    mp3 = capacity.summarize(tracks, "mp3", 80, disc_seconds=21 * 60)  # MP3 CDs go by megabytes:
    assert round(mp3["capacity_mb"]) == 185 and mp3["from_disc"]  # 21 minutes of 2048-byte sectors
    assert mp3["capacity"] == 21 * 60 * 75 * 2048 / capacity.BYTES_PER_SECOND
