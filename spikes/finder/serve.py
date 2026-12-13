# /// script
# requires-python = ">=3.12"
# ///
"""M0 spike (throwaway): serve the watch pages and the sermon videos on 127.0.0.1.

    uv run --script spikes/finder/serve.py [--port 8765]

Then open http://127.0.0.1:8765/ in Safari. Safari blocks a page opened from disk
from playing a video in another folder, and needs HTTP range requests to play
video, which Python's plain http.server lacks. /video/<sermon> streams the
original file named in out/<sermon>/sentences.json.
"""

from __future__ import annotations

import argparse
import html
import json
import mimetypes
import re
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

OUT = Path(__file__).resolve().parent / "out"
CHUNK = 1024 * 1024


def video_for(sermon: str) -> Path | None:
    meta = OUT / sermon / "sentences.json"
    if "/" in sermon or not meta.exists():
        return None
    return Path(json.loads(meta.read_text())["video"])


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(OUT), **kwargs)

    def do_GET(self) -> None:
        path = unquote(self.path.split("?", 1)[0].split("#", 1)[0])
        if path == "/":
            return self.index()
        if path.startswith("/video/"):
            video = video_for(path.removeprefix("/video/"))
            if video is None or not video.exists():
                return self.send_error(HTTPStatus.NOT_FOUND)
            return self.send_video(video)
        if path.startswith("/audio/"):
            return self.send_error(HTTPStatus.NOT_FOUND)
        return super().do_GET()

    def index(self) -> None:
        items = "".join(
            f'<li><a href="/{d.name}/watch.html">{html.escape(d.name)}</a></li>'
            for d in sorted(OUT.iterdir())
            if (d / "watch.html").exists()
        )
        body = f"<!doctype html><meta charset=utf-8><title>M0 clips</title><ul>{items}</ul>"
        data = body.encode()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_video(self, video: Path) -> None:
        size = video.stat().st_size
        start, end = 0, size - 1
        status = HTTPStatus.OK
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m[1] or m[2]):
            if m[1]:
                start = int(m[1])
                end = min(int(m[2]), size - 1) if m[2] else size - 1
            else:  # suffix range: last N bytes
                start = max(0, size - int(m[2]))
            if start > end:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            status = HTTPStatus.PARTIAL_CONTENT
        self.send_response(status)
        ctype = mimetypes.guess_type(video.name)[0] or "video/quicktime"
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with video.open("rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0 and (chunk := f.read(min(CHUNK, left))):
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass  # the player cancelled this range; normal while seeking

    def do_HEAD(self) -> None:
        self.do_GET()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8765)
    a = p.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"Serving http://127.0.0.1:{a.port}/ (Ctrl-C to stop)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
