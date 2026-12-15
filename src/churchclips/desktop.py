"""ChurchClips Finder as a Mac app: the review pages in their own window.

The FastAPI app runs on a free port on 127.0.0.1 in a background thread, and a
pywebview window (WebKit, the engine Safari uses) shows it. Closing the window stops
the server. Nothing listens beyond this computer.
"""

from __future__ import annotations

import json
import logging
import socket
import sys
import threading
import time
from pathlib import Path

from churchclips.core.settings import Settings

log = logging.getLogger(__name__)
APP_NAME = "ChurchClips Finder"
VIDEO_TYPES = ("Videos (*.mp4;*.mov;*.m4v;*.mkv;*.avi;*.mts;*.webm)",)
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".mts", ".webm"}


def dropped_videos(event: dict) -> list[str]:
    """Full paths of the videos in a drop event (pywebview adds pywebviewFullPath)."""
    files = (event.get("dataTransfer") or {}).get("files") or []
    paths = [f.get("pywebviewFullPath") for f in files]
    return [p for p in paths if p and Path(p).suffix.lower() in VIDEO_SUFFIXES]


def listen_for_drops(window) -> None:  # type: ignore[no-untyped-def]
    """Let a sermon video be dragged onto the window from Finder. A page can't learn a
    dropped file's location; pywebview gives it to Python, which hands it to the page."""
    from webview.dom import DOMEventHandler

    def on_drop(event: dict) -> None:
        paths = dropped_videos(event)
        if paths:
            window.evaluate_js(
                f"window.churchclipsDropped && window.churchclipsDropped({json.dumps(paths)})"
            )
        else:
            window.evaluate_js("window.churchclipsDropped && window.churchclipsDropped([])")

    def on_dragover(event: dict) -> None:  # needed so the window accepts the drop
        pass

    document = window.dom.document
    document.events.dragover += DOMEventHandler(on_dragover, True, True, debounce=500)
    document.events.drop += DOMEventHandler(on_drop, True, True)


def free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def server_config(settings: Settings, port: int | None = None):  # type: ignore[no-untyped-def]
    """The uvicorn config for the app's private server: this computer only, a free port."""
    import uvicorn

    from churchclips.web.app import create_app

    return uvicorn.Config(
        create_app(settings),
        host="127.0.0.1",
        port=port or free_port(),
        log_level="warning",
        access_log=False,
    )


def log_file() -> Path:
    folder = Path.home() / "Library" / "Logs" if sys.platform == "darwin" else Path.home()
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{APP_NAME}.log"


class Api:
    """What the pages can ask of the app (window.pywebview.api in JavaScript)."""

    def __init__(self) -> None:
        # Private on purpose: pywebview exposes every public attribute to the page and
        # walks into it on each page load. A public window made it walk the whole
        # window object from a background thread on every navigation.
        self._window = None

    def choose_video(self) -> str | None:
        import webview

        if self._window is None:
            return None
        picked = self._window.create_file_dialog(
            webview.FileDialog.OPEN, directory=str(Path.home() / "Movies"), file_types=VIDEO_TYPES
        )
        return str(picked[0]) if picked else None


def run(settings: Settings) -> None:
    """Start the server and open the window; return when the window is closed."""
    import uvicorn
    import webview

    from churchclips.core.database import upgrade_database

    upgrade_database(settings)
    config = server_config(settings)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True, name="server")
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("The app's server didn't start; see the log for details.")
        time.sleep(0.05)
    url = f"http://127.0.0.1:{config.port}/"
    log.info("Serving on %s", url)

    api = Api()
    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window(
        APP_NAME, url, js_api=api, width=1280, height=900, min_size=(800, 600)
    )
    api._window = window

    def on_loaded() -> None:  # each page
        try:
            listen_for_drops(window)
        except Exception:  # a page left mid-load: drops work again on the next page
            log.exception("Couldn't listen for dropped files on this page")

    window.events.loaded += on_loaded
    try:
        webview.start(private_mode=False)
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def main() -> None:
    """Entry point of the bundled app."""
    from churchclips.core.settings import load_settings

    logging.basicConfig(
        filename=log_file(),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        run(load_settings())
    except Exception:
        log.exception("ChurchClips Finder stopped")
        raise


if __name__ == "__main__":
    main()
