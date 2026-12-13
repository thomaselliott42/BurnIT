import base64
import struct
import zlib

from burnit.insert import cover_png, layout, length, page


def png_bytes() -> bytes:
    """A real 1x1 PNG."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))


def data_url(raw: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(raw).decode()


def test_only_a_png_is_taken_as_the_cover():
    raw = png_bytes()
    assert cover_png(data_url(raw)) == raw
    assert cover_png(base64.b64encode(raw).decode()) == raw
    assert cover_png(data_url(b"GIF89a not a png")) is None
    assert cover_png("data:image/png;base64,!!not base64!!") is None
    assert cover_png("") is None and cover_png(None) is None
    assert cover_png("A" * (12 << 20)) is None  # far too big to be a cover


def test_the_insert_shows_every_name_as_text_and_prints_itself():
    tracks = [{"title": "<b>Loud</b>", "artist": "A & B", "duration": 215.4},
              {"title": "Quiet", "artist": "", "duration": 3725}]
    text = page("Road trip '26 <script>", "audio", tracks, 3944.4, png_bytes())
    assert "<script>" not in text.replace("<script>addEventListener", "")
    assert "Road trip &#x27;26 &lt;script&gt;" in text
    assert "&lt;b&gt;Loud&lt;/b&gt;" in text and "A &amp; B" in text
    assert "3:35" in text and "1:02:05" in text and "Audio CD · 2 tracks · 1:05:44" in text
    assert "data:image/png;base64," + base64.b64encode(png_bytes()).decode() in text
    assert "print()" in text and "width: 120mm" in text and "width: 151mm" in text


def test_long_tracklists_get_more_columns_and_smaller_type():
    assert layout(12) == (1, 9.0)
    assert layout(20) == (2, 8.0)
    assert layout(40) == (3, 6.5)
    assert layout(150) == (4, 5.5)
    assert length(59.6) == "1:00" and length(0) == "0:00"
