"""ChurchClips Finder as a Mac app: the review pages in their own window.

The FastAPI app runs on a free port on 127.0.0.1 in a background thread, and a
pywebview window (WebKit, the engine Safari uses) shows it. Closing the window stops
the server. Nothing listens beyond this computer.
"""

from __future__ import annotations

import json
import logging
import os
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


CLOSING_WORDS = {
    "global.quitConfirmation": "A video is still being sent to YouTube. Close anyway?",
    "global.quit": "Close anyway",
    "global.cancel": "Keep open",
}


def ask_before_closing(window, sender) -> None:  # type: ignore[no-untyped-def]
    """Ask before the window closes while a video is being sent, and only then. pywebview
    asks the question itself, right after this event: a dialog opened from the event would
    hang, because it runs on the window's own thread."""

    def on_closing() -> None:
        window.confirm_close = sender.busy()

    window.events.closing += on_closing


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
        # No logging setup from uvicorn: its console formatter fails in a windowed program
        # on Windows (no console). The app's own log file (log_file) gets uvicorn's messages.
        log_config=None,
    )


def log_file() -> Path:
    if sys.platform == "darwin":
        folder = Path.home() / "Library" / "Logs"
    elif sys.platform == "win32":
        folder = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_NAME / "logs"
    else:
        folder = Path.home() / ".local" / "state" / "churchclips"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{APP_NAME}.log"


def selftest(settings: Settings, say) -> bool:  # type: ignore[no-untyped-def]
    """Check the installed app's own pieces without opening a window: its version, data
    folder, ffmpeg and H.264 encoder (one short clip is encoded and read back), and every
    page of its server. Used by the release build; says "selftest: OK" or what failed."""
    import subprocess
    import tempfile
    import threading
    import urllib.request

    import uvicorn
    from PIL import Image

    from churchclips import __version__
    from churchclips.core.database import upgrade_database
    from churchclips.export.encoders import available_encoders, h264_args
    from churchclips.ingest.audio import bundled_ffmpeg, find_ffmpeg

    ok = True

    def fail(message: str) -> None:
        nonlocal ok
        ok = False
        say(f"FAIL: {message}")

    say(f"version {__version__}")
    say(f"data dir = {settings.paths.data_dir}")
    try:
        ffmpeg = find_ffmpeg(settings)
        say(f"ffmpeg = {ffmpeg}")
        if getattr(sys, "frozen", False) and ffmpeg != bundled_ffmpeg():
            fail("the app is not using the ffmpeg installed with it")
        say("encoders: " + ", ".join(sorted(e for e in available_encoders(ffmpeg) if "264" in e)))
        args = h264_args(ffmpeg)
        say(f"H.264 encoder = {args[1]}")
        with tempfile.TemporaryDirectory() as tmp:
            frame = Path(tmp) / "frame.png"
            Image.new("RGB", (1080, 1920), (212, 87, 42)).save(frame)
            clip = Path(tmp) / "clip.mp4"
            run = subprocess.run(
                [str(ffmpeg), "-nostdin", "-v", "error", "-y", "-loop", "1", "-i", str(frame),
                 "-t", "1", "-r", "30", *args, str(clip)],
                capture_output=True, text=True, timeout=120,
            )  # fmt: skip
            if run.returncode != 0 or not clip.is_file():
                fail(f"ffmpeg could not encode a test clip: {run.stderr.strip()[-300:]}")
            else:
                probe = ffmpeg.with_name("ffprobe" + ffmpeg.suffix)
                info = subprocess.run(
                    [str(probe), "-v", "error", "-select_streams", "v:0", "-show_entries",
                     "stream=codec_name,width,height", "-of", "csv=p=0", str(clip)],
                    capture_output=True, text=True, timeout=60,
                ).stdout.strip()  # fmt: skip
                say(f"test clip = {info}")
                if not info.startswith("h264,1080,1920"):
                    fail(f"the test clip is not 1080x1920 H.264 ({info})")
    except Exception as exc:
        fail(f"ffmpeg: {exc}")

    try:
        upgrade_database(settings)
        config = server_config(settings)
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 30
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        base = f"http://127.0.0.1:{config.port}"
        for page in ("/", "/sermons", "/settings", "/settings/models",
                     "/settings/speech", "/settings/youtube", "/youtube/results", "/privacy",
                     "/whats-new", "/static/app.css", "/static/icon.svg"):  # fmt: skip
            with urllib.request.urlopen(base + page, timeout=30) as response:
                say(f"page {page} = {response.status}")
                if response.status != 200:
                    fail(f"{page} answered {response.status}")
        server.should_exit = True
        thread.join(timeout=10)
    except Exception as exc:
        fail(f"server: {exc}")

    try:
        from zoneinfo import ZoneInfo

        from churchclips.youtube.results import YOUTUBES_DAYS

        say(f"time zones = {ZoneInfo(YOUTUBES_DAYS)}")
    except Exception as exc:
        fail(f"time zones: {exc}")

    from churchclips.youtube.vault import Vault

    vault = Vault()
    say(f"keychain = {vault.where()}")
    if getattr(sys, "frozen", False) and (missing := vault.available()):
        fail(f"keychain: {missing}")

    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        # The fast speech model's libraries and the GPU code that comes with them.
        try:
            import mlx.core as mx
            import parakeet_mlx  # noqa: F401

            total = mx.ones((64, 64)).sum().item()
            say(f"Apple GPU = {mx.default_device()}, MLX {mx.__version__}")
            if total != 64 * 64:
                fail(f"the Apple GPU gave a wrong answer ({total})")
        except Exception as exc:
            fail(f"Parakeet's libraries: {exc}")
    elif sys.platform == "win32" and getattr(sys, "frozen", False):
        # The same model's libraries here. The model itself is not downloaded for this.
        try:
            import numpy as np
            import onnx_asr
            import onnxruntime
            from onnx_asr.preprocessors.numpy_preprocessor import NemoPreprocessorNumpy

            from churchclips.transcribe.repair import speech_frames

            second = np.zeros((1, 16_000), np.float32)
            features, _ = NemoPreprocessorNumpy("nemo128")(second, np.array([16_000]))
            speech_frames(second[0])  # runs a small model on ONNX Runtime
            say(f"Parakeet: {onnx_asr.__name__} on ONNX Runtime {onnxruntime.__version__}")
            if features.shape[1] != 128:
                fail(f"Parakeet's audio features have the wrong shape ({features.shape})")
        except Exception as exc:
            fail(f"Parakeet's libraries: {exc}")

    say("selftest: OK" if ok else "selftest: FAILED")
    return ok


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
    from churchclips.web.app import check_for_updates_in_background
    from churchclips.web.routes.youtube import check_sign_in_in_background

    check_for_updates_in_background(config.app)
    check_sign_in_in_background(config.app)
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
        APP_NAME,
        url,
        js_api=api,
        width=1280,
        height=900,
        min_size=(800, 600),
        localization=CLOSING_WORDS,
    )
    api._window = window
    ask_before_closing(window, config.app.state.sender)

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
    """Entry point of the bundled app. ``--selftest [LOG]`` checks it without a window."""
    from churchclips.core.log import quiet_libraries
    from churchclips.core.settings import load_settings

    if "--selftest" in sys.argv:
        at = sys.argv.index("--selftest")
        target = Path(sys.argv[at + 1]) if len(sys.argv) > at + 1 else None
        lines: list[str] = []

        def say(line: str) -> None:
            lines.append(line)
            if sys.stdout is not None:
                print(line, flush=True)
            if target is not None:
                target.write_text("\n".join(lines) + "\n", encoding="utf-8")

        sys.exit(0 if selftest(load_settings(), say) else 1)

    logging.basicConfig(
        filename=log_file(),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    quiet_libraries()
    try:
        run(load_settings())
    except Exception:
        log.exception("ChurchClips Finder stopped")
        raise


if __name__ == "__main__":
    main()
