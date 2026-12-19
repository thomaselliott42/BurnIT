"""A case insert to print for a burned disc: a page that opens in the web browser and prints.

The front (120 x 120 mm) goes in the jewel case's lid: the cover, with the disc's name on it.
The back (151 x 118 mm) goes behind the tray: the tracklist, with the name on both spines,
which fold at the dashed lines. Print at actual size and cut along the dotted lines.

Every name comes from YouTube or a file, so all of it is escaped: the page shows it as text.
"""

from __future__ import annotations

import base64
import html

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
COVER_LIMIT = 8 << 20  # bytes: a 1200-pixel cover is smaller, even one made of photos


def cover_png(data: str) -> bytes | None:
    """The cover the page drew, from its data: URL (or plain base64), if it really is a PNG."""
    text = str(data or "")
    prefix = "data:image/png;base64,"
    if text.startswith(prefix):
        text = text[len(prefix):]
    if not text or len(text) > COVER_LIMIT * 4 // 3 + 8:
        return None
    try:
        raw = base64.b64decode(text, validate=True)
    except ValueError:  # binascii.Error is one
        return None
    return raw if raw.startswith(PNG_SIGNATURE) else None


def length(seconds: float) -> str:
    total = int(round(seconds or 0))
    hours, rest = divmod(total, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def layout(count: int) -> tuple[int, float]:
    """Columns and point size for this many tracks on the back's 138 x 118 mm."""
    if count <= 14:
        return 1, 9.0
    if count <= 28:
        return 2, 8.0
    if count <= 54:
        return 3, 6.5
    return 4, 5.5


STYLE = """
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; color: #161827; background: #EEF0F6; }
.how { max-width: 151mm; margin: 10mm auto 6mm; font-size: 11pt; line-height: 1.45; }
.how strong { display: block; font-size: 13pt; margin-bottom: 2mm; }
.sheet { width: 151mm; margin: 0 auto 12mm; display: flex; flex-direction: column; gap: 8mm; align-items: flex-start; }
.front, .back { background: #fff; outline: 0.25mm dotted #8A8FA3; print-color-adjust: exact; -webkit-print-color-adjust: exact; }
.front { position: relative; width: 120mm; height: 120mm; overflow: hidden; }
.front img { display: block; width: 100%; height: 100%; }
.front .name { position: absolute; left: 0; right: 0; bottom: 0; padding: 4mm 6mm; background: rgba(22,24,39,.74);
  color: #fff; font-size: 15pt; font-weight: 700; line-height: 1.2; overflow-wrap: anywhere; }
.back { display: grid; grid-template-columns: 6.5mm 138mm 6.5mm; width: 151mm; height: 118mm; overflow: hidden; }
.spine { writing-mode: vertical-rl; display: flex; align-items: center; justify-content: center; overflow: hidden;
  font-size: 7pt; font-weight: 700; white-space: nowrap; padding: 3mm 0; }
.spine.left { transform: rotate(180deg); }
.list { border-left: 0.25mm dashed #B4B8C8; border-right: 0.25mm dashed #B4B8C8; padding: 6mm 7mm 5mm;
  display: flex; flex-direction: column; gap: 3mm; overflow: hidden; }
.list h1 { font-size: 12pt; line-height: 1.2; overflow-wrap: anywhere; }
.list ol { list-style: none; flex: 1 1 auto; column-gap: 5mm; overflow: hidden; }
.list li { display: flex; gap: 2mm; break-inside: avoid; line-height: 1.35; }
.list li .n { flex: none; min-width: 1.6em; color: #6B7085; text-align: right; }
.list li .t { flex: 1 1 auto; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.list li .a { color: #6B7085; }
.list li .d { flex: none; color: #6B7085; font-variant-numeric: tabular-nums; }
.list .total { font-size: 8pt; color: #6B7085; }
@page { margin: 10mm; }
@media print {
  body { background: #fff; }
  .how { display: none; }
  .sheet { margin: 0; }
}
"""


def page(name: str, mode: str, tracks: list[dict], total: float, cover: bytes) -> str:
    """The insert as a whole web page, which asks to print once it has loaded."""
    title = html.escape(name or "Untitled mix")
    columns, size = layout(len(tracks))
    rows = []
    for n, t in enumerate(tracks, 1):
        artist = str(t.get("artist") or "")
        rows.append(
            f'<li><span class="n">{n}</span><span class="t">{html.escape(str(t.get("title") or "Untitled"))}'
            + (f' <span class="a">– {html.escape(artist)}</span>' if artist else "")
            + f'</span><span class="d">{length(float(t.get("duration") or 0))}</span></li>')
    kind = "MP3 CD" if mode == "mp3" else "Audio CD"
    count = f"{len(tracks)} track{'' if len(tracks) == 1 else 's'}"
    image = base64.b64encode(cover).decode("ascii")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title} – case insert</title>
<style>{STYLE}</style>
</head>
<body>
<p class="how"><strong>Your case insert for “{title}”</strong>
Print this page at actual size (100%, not “fit to page”). Cut along the dotted lines: the square
goes in the front of the case, and the long card goes behind the tray, folded at the dashed lines.</p>
<div class="sheet">
  <section class="front" aria-label="Front">
    <img src="data:image/png;base64,{image}" alt="">
    <div class="name">{title}</div>
  </section>
  <section class="back" aria-label="Back">
    <div class="spine left">{title}</div>
    <div class="list">
      <h1>{title}</h1>
      <ol style="columns: {columns}; font-size: {size}pt">{"".join(rows)}</ol>
      <p class="total">{kind} · {count} · {length(total)}</p>
    </div>
    <div class="spine right">{title}</div>
  </section>
</div>
<script>addEventListener("load", function () {{ setTimeout(function () {{ print(); }}, 400); }});</script>
</body>
</html>
"""
