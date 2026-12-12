"""A small web server on this computer only (127.0.0.1) for the window: the page itself and the audio.

Serving the page and the audio from the same place keeps the page's Content Security
Policy simple ('self' only). The audio lives under /media/<random token>/, so a web page
open in a normal browser can't guess its way to your downloads.

Songs are kept in the format they came in (see Ffmpeg.store). The page says which formats
its window can play (?can=webm,m4a,mp3,flac); one it can't is played from a FLAC or WAV
copy made the first time it's asked for, in the cache's play folder.
"""

from __future__ import annotations

import mimetypes
import os
import secrets
import threading
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

import bottle

from .audio import Ffmpeg
from .cache import AUDIO, AudioCache, valid_key
from .engines import EngineError

TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8", ".wav": "audio/wav", ".ico": "image/x-icon", **AUDIO,
}


class _Threading(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class _Quiet(WSGIRequestHandler):
    def log_message(self, *args) -> None:
        pass


class AppServer:
    def __init__(self, ui_dir: Path, cache: AudioCache, ffmpeg: Ffmpeg):
        self.ui_dir = Path(ui_dir).resolve()
        self.cache = cache
        self.ffmpeg = ffmpeg
        self.token = secrets.token_hex(16)
        self.media_base = f"/media/{self.token}"
        self.url = ""
        self._httpd = None
        self._copying: dict[str, threading.Lock] = {}
        self._copying_lock = threading.Lock()
        self.app = self._routes()

    def _routes(self) -> bottle.Bottle:
        app = bottle.Bottle()

        @app.hook("after_request")
        def headers() -> None:
            bottle.response.set_header("X-Content-Type-Options", "nosniff")
            bottle.response.set_header("Referrer-Policy", "no-referrer")

        @app.get("/")
        def home():
            return bottle.redirect("/index.html")

        @app.get("/media/<token>/track/<key>")
        def track(token: str, key: str):
            src = self._source(token, key)
            can = bottle.request.query.get("can")
            if can is not None and src.suffix.lstrip(".") not in can.split(","):
                src = self._playable(key, src, ".flac" if "flac" in can.split(",") else ".wav")
            return bottle.static_file(src.name, root=str(src.parent), mimetype=TYPES[src.suffix])

        @app.get("/media/<token>/clip/<key>")
        def clip(token: str, key: str):
            src = self._source(token, key)
            dest = self.cache.clip(key)
            if not dest.is_file():
                length = float(self.cache.meta(key).get("duration") or 0) or self.ffmpeg.duration(src)
                try:
                    self.ffmpeg.make_clip(src, dest, length)
                except EngineError:
                    bottle.abort(500, "couldn't make a clip")
            return bottle.static_file(dest.name, root=str(dest.parent), mimetype="audio/wav")

        @app.get("/media/<token>/snippet/<key>")
        def snippet(token: str, key: str):
            src = self._source(token, key)
            try:
                at = max(0.0, float(bottle.request.query.get("at") or 0))
                length = max(1.0, min(40.0, float(bottle.request.query.get("len") or 30)))
            except ValueError:
                bottle.abort(400, "bad position")
            known = float(self.cache.meta(key).get("duration") or 0)
            if known > 0:
                at = min(at, max(0.0, known - 1.0))  # never past the end: that would be no audio at all
            try:
                data = self.ffmpeg.snippet(src, at, length)
            except EngineError:
                bottle.abort(500, "couldn't read the audio")
            bottle.response.content_type = "audio/wav"
            bottle.response.set_header("Cache-Control", "no-store")
            bottle.response.set_header("X-Start", f"{at:.3f}")  # where it starts: earlier than asked near the end
            return data

        @app.get("/<path:path>")
        def files(path: str):
            mimetype = TYPES.get(Path(path).suffix.lower()) or mimetypes.guess_type(path)[0] or "application/octet-stream"
            response = bottle.static_file(path, root=str(self.ui_dir), mimetype=mimetype)
            if isinstance(response, bottle.HTTPResponse) and response.status_code == 200:
                response.set_header("Cache-Control", "no-cache")
            return response

        return app

    def _source(self, token: str, key: str) -> Path:
        if not secrets.compare_digest(token, self.token) or not valid_key(key):
            bottle.abort(404, "not found")
        src = self.cache.path(key)
        if not src.is_file():
            bottle.abort(404, "not downloaded")
        return src

    def _playable(self, key: str, src: Path, ext: str) -> Path:
        """A copy of a song the window can play, made once (until BurnIT next starts)."""
        dest = self.cache.playable(key, ext)
        with self._copying_lock:
            lock = self._copying.setdefault(dest.name, threading.Lock())
        with lock:  # the window asks for the same song twice at once, as it starts and seeks
            try:
                if dest.is_file() and dest.stat().st_mtime >= src.stat().st_mtime:
                    return dest
            except OSError:
                pass
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".part")
            codec = ["-c:a", "flac", "-compression_level", "0", "-f", "flac"] if ext == ".flac" else \
                ["-c:a", "pcm_s16le", "-f", "wav"]
            try:
                self.ffmpeg.run(["-y", "-i", str(src), "-map", "0:a:0", "-ac", "2", "-ar", "44100", *codec, str(tmp)])
                os.replace(tmp, dest)
            except (EngineError, OSError):
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                bottle.abort(500, "couldn't make a copy this window can play")
        return dest

    def start(self) -> str:
        self._httpd = make_server("127.0.0.1", 0, self.app, server_class=_Threading, handler_class=_Quiet)
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        return self.url

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
