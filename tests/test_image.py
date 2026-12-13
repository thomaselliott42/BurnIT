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


# ---------------------------------------------------------------------- reading a CUE sheet

import wave  # noqa: E402

import pytest  # noqa: E402

from burnit.image import (CueTrack, cue_frames, cue_words, extract, find_beside, read_cue, silent,  # noqa: E402
                          track_seconds)


def raw_audio(*parts: tuple[int, int]) -> bytes:
    """Raw CD audio: (sectors, sample value) stretches, 0 being silence."""
    out = b""
    for sectors, value in parts:
        out += value.to_bytes(2, "little", signed=True) * (sectors * SECTOR // 2)
    return out


def test_cue_times_and_words_are_read():
    assert cue_frames("03:02:07") == 150 + 60 * 75 * 3 + 7
    assert cue_frames("80:00:00") == 80 * 60 * 75
    with pytest.raises(ValueError):
        cue_frames("3:2")
    assert cue_words('FILE "My Album.bin" BINARY') == ["FILE", "My Album.bin", "BINARY"]
    assert cue_words('  TITLE ""') == ["TITLE", ""]


def test_a_cue_sheet_gives_each_track_its_name_and_place(tmp_path):
    (tmp_path / "Live.bin").write_bytes(raw_audio((300, 1000), (150, 0), (450, 2000)))
    (tmp_path / "Live.cue").write_bytes(
        'REM made elsewhere\r\nPERFORMER "Ada"\r\nTITLE "Live at Home"\r\nFILE "Live.bin" BINARY\r\n'
        '  TRACK 01 AUDIO\r\n    TITLE "Hello"\r\n    INDEX 01 00:00:00\r\n'
        '  TRACK 02 AUDIO\r\n    TITLE "Goodbye"\r\n    PERFORMER "Bo"\r\n    INDEX 00 00:04:00\r\n'
        '    INDEX 01 00:06:00\r\n'.encode())
    sheet = read_cue(tmp_path / "Live.cue")
    assert (sheet.title, sheet.performer) == ("Live at Home", "Ada")
    one, two = sheet.tracks
    assert (one.number, one.title, one.performer, one.index1, one.end) == (1, "Hello", "", 0, 300)
    assert (two.number, two.title, two.performer, two.index0, two.index1, two.end) == (2, "Goodbye", "Bo", 300, 450, None)
    assert one.file == two.file == tmp_path / "Live.bin"
    assert sheet.files() == [tmp_path / "Live.bin"]
    assert track_seconds(one) == 4.0  # up to the gap before track 2, which is silence
    assert track_seconds(two) == 6.0  # to the end of the file


def test_music_in_the_gap_stays_with_the_track_before(tmp_path):
    (tmp_path / "a.bin").write_bytes(raw_audio((300, 1000), (150, 500), (75, 2000)))
    (tmp_path / "a.cue").write_text('FILE "a.bin" BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n'
                                    'TRACK 02 AUDIO\nINDEX 00 00:04:00\nINDEX 01 00:06:00\n')
    one, _two = read_cue(tmp_path / "a.cue").tracks
    assert one.end == 450  # a live album's applause isn't lost
    assert silent(tmp_path / "a.bin", 0, 0)
    assert not silent(tmp_path / "a.bin", 300, 450)


def test_a_track_is_cut_out_of_the_bin_as_a_wav(tmp_path):
    (tmp_path / "a.bin").write_bytes(raw_audio((75, 1000), (75, 0), (75, 2000)))
    (tmp_path / "a.cue").write_text('FILE "a.bin" BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n'
                                    'TRACK 02 AUDIO\nINDEX 00 00:01:00\nINDEX 01 00:02:00\n')
    one, two = read_cue(tmp_path / "a.cue").tracks
    extract(one, tmp_path / "one.wav", ffmpeg=None)
    extract(two, tmp_path / "two.wav", ffmpeg=None)
    with wave.open(str(tmp_path / "one.wav")) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (2, 2, 44100, 44100)
        assert w.readframes(1) == (1000).to_bytes(2, "little") * 2
    with wave.open(str(tmp_path / "two.wav")) as w:
        assert w.getnframes() == 44100
        assert w.readframes(1) == (2000).to_bytes(2, "little") * 2


def test_big_endian_audio_is_turned_round(tmp_path):
    (tmp_path / "a.bin").write_bytes((1000).to_bytes(2, "big") * (75 * SECTOR // 2))
    (tmp_path / "a.cue").write_text('FILE "a.bin" MOTOROLA\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n')
    (track,) = read_cue(tmp_path / "a.cue").tracks
    extract(track, tmp_path / "t.wav", ffmpeg=None)
    with wave.open(str(tmp_path / "t.wav")) as w:
        assert w.readframes(1) == (1000).to_bytes(2, "little") * 2


def test_a_sheet_of_music_files_is_cut_with_ffmpeg(tmp_path):
    for name in ("one.wav", "two.wav"):
        (tmp_path / name).write_bytes(b"RIFF")
    (tmp_path / "a.cue").write_text('FILE "one.wav" WAVE\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n'
                                    'TRACK 02 AUDIO\nINDEX 01 03:00:00\n'
                                    'FILE "two.wav" WAVE\nTRACK 03 AUDIO\nINDEX 01 00:00:00\n')
    sheet = read_cue(tmp_path / "a.cue")
    one, two, three = sheet.tracks
    assert (one.file_type, one.end, two.end, three.end) == ("WAVE", 3 * 60 * 75, None, None)
    assert two.file == one.file and three.file == tmp_path / "two.wav"
    assert track_seconds(two, file_seconds=200.0) == 20.0  # the rest of one.wav
    ran = []

    class FakeFfmpeg:
        def run(self, args, **_):
            ran.append(args)

    extract(one, tmp_path / "x.wav", FakeFfmpeg())
    extract(two, tmp_path / "y.wav", FakeFfmpeg())
    assert ran[0][:6] == ["-y", "-ss", "0.000000", "-i", str(tmp_path / "one.wav"), "-t"]
    assert ran[0][6] == "180.000000"
    assert ran[1][:5] == ["-y", "-ss", "180.000000", "-i", str(tmp_path / "one.wav")] and "-t" not in ran[1]


def test_the_file_a_sheet_names_is_found_even_when_moved_or_renamed(tmp_path):
    (tmp_path / "Album.BIN").write_bytes(b"")
    cue = tmp_path / "Album.cue"
    assert find_beside(cue, r"C:\Rips\album.bin", only=True) == tmp_path / "Album.BIN"
    assert find_beside(cue, "old name.bin", only=True) == tmp_path / "Album.BIN"  # the sheet's own name
    with pytest.raises(ValueError, match="isn’t next to it"):
        find_beside(cue, "old name.bin", only=False)


def test_sheets_burnit_cant_use_say_why(tmp_path):
    cue = tmp_path / "a.cue"
    cue.write_text("REM nothing here\n")
    with pytest.raises(ValueError, match="no tracks"):
        read_cue(cue)
    cue.write_text("TRACK 01 AUDIO\nINDEX 01 00:00:00\n")
    with pytest.raises(ValueError, match="before the file"):
        read_cue(cue)
    (tmp_path / "a.bin").write_bytes(b"")
    cue.write_text('FILE "a.bin" BINARY\nTRACK 01 AUDIO\nINDEX 01 soon\n')
    with pytest.raises(ValueError, match="can’t read"):
        read_cue(cue)
    cue.write_text('FILE "a.bin" BINARY\nTRACK 01 AUDIO\n')
    with pytest.raises(ValueError, match="doesn’t say where it starts"):
        read_cue(cue)
    cue.write_text('FILE "gone.bin" BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n'
                   'FILE "b.bin" BINARY\nTRACK 02 AUDIO\nINDEX 01 00:00:00\n')
    with pytest.raises(ValueError, match="isn’t next to it"):
        read_cue(cue)


def test_data_tracks_are_kept_apart_and_windows_text_is_read(tmp_path):
    (tmp_path / "game.bin").write_bytes(b"")
    (tmp_path / "game.cue").write_bytes('FILE "game.bin" BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00\n'
                                        'TRACK 02 AUDIO\nTITLE "Café"\nINDEX 01 01:00:00\n'.encode("cp1252"))
    sheet = read_cue(tmp_path / "game.cue")
    assert [t.number for t in sheet.audio()] == [2]
    assert sheet.audio()[0].title == "Café"
    assert sheet.tracks[0].kind == "MODE1/2352"
    assert isinstance(sheet.tracks[0], CueTrack)


def pcm_wav(path, *parts):
    """A CD-quality WAV: (seconds, sample value) stretches, 0 being silence."""
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        for seconds, value in parts:
            w.writeframes(value.to_bytes(2, "little", signed=True) * int(seconds * 44100 * 2))
    return path


def test_a_file_per_track_with_the_gaps_on_the_file_before_plays_each_song(tmp_path):
    for n in (1, 2, 3):
        (tmp_path / f"0{n}.flac").write_bytes(b"fLaC")
    (tmp_path / "a.cue").write_text(
        'FILE "01.flac" WAVE\n  TRACK 01 AUDIO\n    INDEX 01 00:00:00\n'
        '  TRACK 02 AUDIO\n    INDEX 00 04:00:00\n'
        'FILE "02.flac" WAVE\n    INDEX 01 00:00:00\n'
        '  TRACK 03 AUDIO\n    INDEX 00 03:00:00\n'
        'FILE "03.flac" WAVE\n    INDEX 01 00:00:00\n')  # how EAC rips "with gaps (noncompliant)"
    sheet = read_cue(tmp_path / "a.cue")
    assert [(t.file.name, t.index0, t.index1, t.end) for t in sheet.tracks] == [
        ("01.flac", None, 0, None), ("02.flac", None, 0, None), ("03.flac", None, 0, None)]
    assert [f.name for f in sheet.files()] == ["01.flac", "02.flac", "03.flac"]


def test_a_gap_in_a_music_file_is_dropped_only_when_its_silent(tmp_path):
    pcm_wav(tmp_path / "quiet.wav", (4, 900), (2, 0), (3, 900))
    pcm_wav(tmp_path / "live.wav", (4, 900), (2, 300), (3, 900))
    (tmp_path / "album.flac").write_bytes(b"fLaC")
    for name in ("quiet.wav", "live.wav", "album.flac"):
        (tmp_path / "a.cue").write_text(f'FILE "{name}" WAVE\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n'
                                        'TRACK 02 AUDIO\nINDEX 00 00:04:00\nINDEX 01 00:06:00\n')
        one = read_cue(tmp_path / "a.cue").tracks[0]
        # A silent gap goes (every CD gets its own); applause, or a gap in a FLAC that would have
        # to be decoded to check, stays on the end of the track before.
        assert one.end == {"quiet.wav": 300, "live.wav": 450, "album.flac": 450}[name], name
