"""Fetch the real yt-dlp and Deno the way the app does, then download through them.

    python tests/e2e/real_download.py [youtube-link]

Without a link it downloads from a small local web server (yt-dlp's generic downloader),
which checks the whole pipeline (fetch tools, verify checksums, download, convert to FLAC)
without needing YouTube. With a link it does the real thing, metadata first.
"""

from __future__ import annotations

import functools
import sys
import tempfile
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from burnit.audio import Ffmpeg  # noqa: E402
from burnit.engines import TrackInfo  # noqa: E402
from burnit.engines.tools import ToolManager  # noqa: E402
from burnit.engines.ytdlp import YtDlp  # noqa: E402


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def main() -> int:
    link = sys.argv[1] if len(sys.argv) > 1 else ""
    ffmpeg = Ffmpeg()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        tools = ToolManager(tmp / "tools", ffmpeg=ffmpeg)
        print("Fetching yt-dlp and Deno from GitHub...")
        started = time.monotonic()
        tools.install(lambda items: None)
        for item in tools.status():
            print(f"  {item['name']:8} {item['status']:8} {item['version']}")
        print(f"  took {time.monotonic() - started:.0f} s")
        assert tools.ready(), "tools aren't ready"

        yt = YtDlp(tools, ffmpeg, tmp / "work")
        if link:
            infos = yt.resolve(link)
            print("Resolved:", [(i.title, i.artist, i.duration) for i in infos[:3]])
            info = infos[0]
        else:
            site = tmp / "site"
            site.mkdir()
            ffmpeg.synth(site / "song.flac", "real download", 30)
            ffmpeg.to_mp3(site / "song.flac", site / "song.mp3", "Song", "Band", 1, "Album")
            server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(site)))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            info = TrackInfo(f"http://127.0.0.1:{server.server_address[1]}/song.mp3", "Song", "Band", 30.0, "local1")
        seen: list[float] = []
        dest = tmp / f"{info.key}.flac"
        meta = yt.download(info, dest, seen.append, threading.Event())
        print(f"Downloaded {dest.stat().st_size // 1024} KB FLAC, {ffmpeg.duration(dest):.1f} s, loudness {meta}")
        print(f"Progress reports: {len(seen)}, last {seen[-1]:.2f}")
        assert dest.is_file() and seen and seen[-1] > 0.99
    print("\nThe real download engine works.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
