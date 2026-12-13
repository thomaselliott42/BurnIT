import io

from burnit.audio import SECTOR
from burnit.image import (GAP_SECTORS, ImageTrack, append_audio, cue_bytes, cue_sheet, cue_text, cue_time,
                          disc_performer, write_gap)


def test_cue_times_count_75_sectors_a_second():
    assert cue_time(0) == "00:00:00"
    assert cue_time(74) == "00:00:74"
    assert cue_time(75) == "00:01:00"
    assert cue_time(150 + 60 * 75 * 3 + 7) == "03:02:07"


def test_cue_text_has_no_quotes_or_line_breaks_and_fits():
    assert cue_text('Say "hi"\nnow') == "Say 'hi' now"
    assert cue_text("  spaced   out  ") == "spaced out"
    assert len(cue_text("x" * 200)) == 80
    assert cue_text("") == ""


def test_the_disc_performer_is_the_one_artist_or_various():
    assert disc_performer(["Ada", "Ada", ""]) == "Ada"
    assert disc_performer(["Ada", "Bo"]) == "Various Artists"
    assert disc_performer(["", " "]) == ""


def test_the_cue_sheet_lists_every_track_with_its_gap():
    tracks = [
        ImageTrack("One", "Ada", start=0),
        ImageTrack('Two "live"', "Bo", start=1000 + GAP_SECTORS, gap=1000),
    ]
    text = cue_sheet("Road trip.bin", "Road trip", "Various Artists", tracks)
    assert text.split("\r\n") == [
        'TITLE "Road trip"',
        'PERFORMER "Various Artists"',
        'FILE "Road trip.bin" BINARY',
        "  TRACK 01 AUDIO",
        '    TITLE "One"',
        '    PERFORMER "Ada"',
        "    INDEX 01 00:00:00",
        "  TRACK 02 AUDIO",
        "    TITLE \"Two 'live'\"",
        '    PERFORMER "Bo"',
        "    INDEX 00 00:13:25",
        "    INDEX 01 00:15:25",
        "",
    ]


def test_cue_sheets_are_plain_ascii_unless_they_need_more():
    assert cue_bytes('TITLE "Abc"') == b'TITLE "Abc"'
    assert cue_bytes('TITLE "Café"') == '﻿TITLE "Café"'.encode("utf-8")


def test_audio_goes_in_as_whole_sectors(tmp_path):
    whole, short = tmp_path / "whole.raw", tmp_path / "short.raw"
    whole.write_bytes(b"\1" * (SECTOR * 3))
    short.write_bytes(b"\2" * (SECTOR + 10))
    out = io.BytesIO()
    assert append_audio(out, whole) == 3
    assert write_gap(out) == GAP_SECTORS
    assert append_audio(out, short) == 2
    data = out.getvalue()
    assert len(data) == SECTOR * (3 + GAP_SECTORS + 2)
    assert data[SECTOR * 3:SECTOR * (3 + GAP_SECTORS)] == bytes(SECTOR * GAP_SECTORS)
    assert data[-SECTOR + 10:] == bytes(SECTOR - 10)  # the last sector finished with silence
