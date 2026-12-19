"""The local server that gives the window its page and its audio."""

import http.client
import urllib.error
import urllib.request

import pytest

from burnit.audio import Ffmpeg
from burnit.cache import AudioCache
from burnit.server import AppServer

FFMPEG = Ffmpeg()
pytestmark = pytest.mark.skipif(not FFMPEG.available, reason="ffmpeg isn't available")


@pytest.fixture()
def server(tmp_path):
    ui = tmp_path / "ui"
    (ui / "js").mkdir(parents=True)
    (ui / "index.html").write_text("<!doctype html><title>BurnIT</title>")
    (ui / "js" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("not for the page")
    cache = AudioCache(tmp_path / "audio")
    FFMPEG.synth(cache.path("song1"), "song", 20)
    cache.save_meta("song1", {"duration": 20.0})
    s = AppServer(ui, cache, FFMPEG)
    s.start()
    yield s
    s.stop()


def get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def test_the_page_and_scripts_come_with_the_right_types(server):
    status, headers, body = get(server.url + "/index.html")
    assert status == 200 and headers["Content-Type"].startswith("text/html") and b"BurnIT" in body
    status, headers, _ = get(server.url + "/js/app.js")
    assert headers["Content-Type"].startswith("text/javascript")  # worklets refuse anything else
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_nothing_outside_the_ui_folder_is_served(server):
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/js/../../secret.txt"):
        conn = http.client.HTTPConnection("127.0.0.1", int(server.url.rsplit(":", 1)[1]), timeout=10)
        conn.request("GET", path)
        response = conn.getresponse()
        assert response.status in (403, 404) and b"not for the page" not in response.read()


def test_audio_needs_the_secret_token(server):
    assert get(server.url + "/media/wrongtoken/track/song1")[0] == 404
    assert get(server.url + server.media_base + "/track/nosuchsong")[0] == 404
    assert get(server.url + server.media_base + "/track/..%2Fsecret")[0] == 404


def test_tracks_can_be_seeked(server):
    status, headers, body = get(server.url + server.media_base + "/track/song1", {"Range": "bytes=0-99"})
    assert status == 206 and len(body) == 100 and headers["Content-Type"] == "audio/flac"
    assert body[:4] == b"fLaC"


def test_clips_and_snippets_are_wav(server):
    status, headers, body = get(server.url + server.media_base + "/clip/song1")
    assert status == 200 and body[:4] == b"RIFF" and server.cache.clip("song1").is_file()
    assert FFMPEG.duration(server.cache.clip("song1")) == pytest.approx(14.0, abs=0.1)
    status, headers, body = get(server.url + server.media_base + "/snippet/song1?at=5&len=8")
    assert status == 200 and body[:4] == b"RIFF"
    assert len(body) == pytest.approx(8 * 22050 * 2 + 44, abs=200)  # mono, 22 kHz, 8 seconds
    assert get(server.url + server.media_base + "/snippet/song1?at=nope")[0] == 400


def test_songs_come_in_their_own_format_or_one_the_window_can_play(server):
    cache = server.cache
    src = cache.folder.parent / "song2-source.wav"
    FFMPEG.synth(src.with_suffix(".flac"), "two", 6)
    FFMPEG.store(src.with_suffix(".flac"), cache.new_path("song2"), 6.0)  # lossless in: FLAC
    FFMPEG.run(["-y", "-i", str(cache.path("song2")), "-c:a", "aac", str(cache.folder / "song2.m4a")])
    cache.settle("song2")  # the newest copy stays: as if YouTube had sent AAC
    assert cache.path("song2").suffix == ".m4a" and cache.keys() == {"song1", "song2"}
    kept = cache.path("song2").read_bytes()
    base = server.url + server.media_base + "/track/song2"

    for query in ("", "?can=webm,m4a,mp3,flac,wav"):  # it plays: as it is
        status, headers, body = get(base + query)
        assert status == 200 and headers["Content-Type"] == "audio/mp4" and body == kept

    status, headers, body = get(base + "?can=webm,mp3,flac,wav", {"Range": "bytes=0-99"})  # no AAC here
    assert status == 206 and headers["Content-Type"] == "audio/flac" and body[:4] == b"fLaC"
    assert FFMPEG.duration(cache.playable("song2", ".flac")) == pytest.approx(6.0, abs=0.1)
    status, headers, body = get(base + "?can=wav")  # the last try, for one that wouldn't play
    assert status == 200 and headers["Content-Type"] == "audio/wav" and body[:4] == b"RIFF"
    assert get(server.url + server.media_base + "/snippet/song2?at=1&len=2")[2][:4] == b"RIFF"  # scratching too

    cache.remove("song2")  # the copies go with it
    assert not list(cache.play.glob("song2.*")) and get(base)[0] == 404


def test_pictures_need_the_secret_token_too(server, tmp_path):
    art = server.cache.art("song1")
    art.parent.mkdir(parents=True, exist_ok=True)
    art.write_bytes(b"\xff\xd8\xff a song's picture")
    status, headers, body = get(server.url + server.media_base + "/art/song1")
    assert status == 200 and headers["Content-Type"] == "image/jpeg" and body.endswith(b"picture")
    assert get(server.url + "/media/wrongtoken/art/song1")[0] == 404
    assert get(server.url + server.media_base + "/art/nosuchsong")[0] == 404
    assert get(server.url + server.media_base + "/art/..%2Fsong1")[0] == 404

    cover = tmp_path / "covers" / "disc1.jpg"
    cover.parent.mkdir()
    cover.write_bytes(b"\xff\xd8\xff a disc's own cover")
    assert get(server.url + server.media_base + "/cover/disc1")[0] == 404  # until the controller says where they are
    server.covers = lambda disc_id: cover if disc_id == "disc1" else None
    assert get(server.url + server.media_base + "/cover/disc1")[2].endswith(b"cover")
    assert get(server.url + server.media_base + "/cover/disc2")[0] == 404
    assert get(server.url + "/media/wrongtoken/cover/disc1")[0] == 404
    assert get(server.url + "/media/%C3%A9t%C3%A9/cover/disc1")[0] == 404  # not a 500
