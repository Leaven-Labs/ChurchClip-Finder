from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from churchclips.core.settings import Settings, load_settings
from churchclips.export import encoders
from churchclips.ingest import audio
from churchclips.web.app import create_app
from churchclips.web.jobs import Job


def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), base_url="http://127.0.0.1")


def wait(c: TestClient, kind: str, key: str) -> Job:
    jobs = c.app.state.jobs  # type: ignore[attr-defined]
    for _ in range(200):
        job = jobs.find(kind, key)
        if job is not None and job.status != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("job didn't finish")


# --- encoders -------------------------------------------------------------------------------


class FakeRun:
    def __init__(self, listing: str) -> None:
        self.stdout = listing


def fake_encoders(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    listing = "Encoders:\n V..... = Video\n ------\n" + "".join(
        f" V....D {n:<20} something\n" for n in names
    )
    monkeypatch.setattr(encoders.subprocess, "run", lambda *a, **k: FakeRun(listing))
    encoders.available_encoders.cache_clear()


def test_x264_is_used_when_there(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_encoders(monkeypatch, "libx264", "h264_videotoolbox")
    args = encoders.h264_args(Path("/x/ffmpeg"), crf=20)
    assert args[:2] == ["-c:v", "libx264"] and "20" in args


def test_videotoolbox_without_x264(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_encoders(monkeypatch, "h264_videotoolbox", "aac")
    args = encoders.h264_args(Path("/app/ffmpeg"), bitrate="10M")
    assert args[:2] == ["-c:v", "h264_videotoolbox"] and "10M" in args
    assert "yuv420p" in args


def test_no_h264_encoder_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_encoders(monkeypatch, "mpeg4", "aac")
    with pytest.raises(RuntimeError, match=r"no H\.264 encoder"):
        encoders.h264_args(Path("/odd/ffmpeg"))


# --- the ffmpeg inside the app ------------------------------------------------------------


def test_the_apps_own_ffmpeg_is_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    contents = tmp_path / "ChurchClips Finder.app" / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    (contents / "MacOS" / "ChurchClips Finder").write_text("", encoding="utf-8")
    name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    bundled = contents / "Resources" / "ffmpeg" / name
    bundled.parent.mkdir(parents=True)
    bundled.write_text("", encoding="utf-8")
    assert audio.bundled_ffmpeg() is None  # not running as the app
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(contents / "MacOS" / "ChurchClips Finder"))
    assert audio.bundled_ffmpeg() == bundled.resolve()
    assert audio.find_ffmpeg(Settings()) == bundled.resolve()  # before PATH and Homebrew


# --- Add a sermon ----------------------------------------------------------------------------


def test_add_page_lists_new_videos(tmp_path: Path) -> None:
    movies = Path.home() / "Movies"
    movies.mkdir(parents=True, exist_ok=True)
    (movies / "week 1.mov").write_bytes(b"x")
    (movies / "notes.txt").write_text("not a video", encoding="utf-8")
    (movies / ".hidden.mp4").write_bytes(b"x")
    page = client(load_settings()).get("/sermons/new").text
    assert "week 1.mov" in page
    assert "notes.txt" not in page and ".hidden.mp4" not in page
    assert 'href="/sermons/new"' in client(load_settings()).get("/").text  # button on the list


def test_add_refuses_a_file_that_isnt_a_video(tmp_path: Path) -> None:
    (tmp_path / "list.txt").write_text("x", encoding="utf-8")
    page = client(load_settings()).post("/sermons/new", data={"path": str(tmp_path / "list.txt")})
    assert "Not a video file" in page.text


def test_add_transcribes_then_says_when_no_model_is_set_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from churchclips import llm
    from churchclips.transcribe import pipeline

    video = tmp_path / "sermon.mp4"
    video.write_bytes(b"x")
    stages: list[tuple[str, float | None]] = []

    def fake_transcribe(settings, path, progress=None):  # type: ignore[no-untyped-def]
        for stage in (("Extracting the audio", None), ("Transcribing", 0.5)):
            progress(*stage)
            stages.append(stage)
        return pipeline.TranscribeSummary(7, 1, "t", "h", False, "fake", "m", 60.0, 10, 2, 1.0, 1.0)

    def no_model(settings):  # type: ignore[no-untyped-def]
        raise llm.LLMError("LM Studio isn't answering at http://127.0.0.1:1234/v1.")

    monkeypatch.setattr(pipeline, "transcribe_video", fake_transcribe)
    monkeypatch.setattr(llm, "get_provider", no_model)
    c = client(load_settings())
    started = c.post("/sermons/new", data={"path": str(video)})
    assert started.status_code == 200
    job = wait(c, "add", str(video.resolve()))
    assert job.status == "failed"
    assert "no model is set up" in job.message and "Settings" in job.message
    assert job.link == "/sermons/7"  # the transcript is kept: review link still offered
    assert stages == [("Extracting the audio", None), ("Transcribing", 0.5)]


# --- Model setup on the Settings page ----------------------------------------------------


def test_choosing_lm_studio_is_saved(tmp_path: Path) -> None:
    c = client(load_settings())
    page = c.post(
        "/settings/model",
        data={
            "provider": "openai_compatible",
            "lm_url": "http://127.0.0.1:1234/v1/",
            "lm_model": "m1",
        },
    ).text
    assert "Saved." in page
    s = load_settings()
    assert s.llm.provider == "openai_compatible"
    assert s.llm.openai_compatible.base_url == "http://127.0.0.1:1234/v1"
    assert s.llm.openai_compatible.model == "m1"
    assert c.app.state.settings.llm.provider == "openai_compatible"  # type: ignore[attr-defined]


def test_lm_studio_models_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    from churchclips.web.routes import model_setup

    body = {"data": [{"id": "qwen4-35b"}, {"id": "text-embedding-x"}, {"id": "gemma-4"}]}

    class Response(io.BytesIO):
        def __enter__(self):  # type: ignore[no-untyped-def]
            return self

        def __exit__(self, *a):  # type: ignore[no-untyped-def]
            return False

    monkeypatch.setattr(
        model_setup.urllib.request,
        "urlopen",
        lambda url, timeout: Response(json.dumps(body).encode()),
    )
    options = client(load_settings()).get("/settings/model/lmstudio?lm_url=http://x:1234/v1").text
    assert "qwen4-35b" in options and "gemma-4" in options
    assert "embedding" not in options  # embedding models can't find clips


def test_lm_studio_unreachable_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    from churchclips.web.routes import model_setup

    def refuse(url, timeout):  # type: ignore[no-untyped-def]
        raise OSError("Connection refused")

    monkeypatch.setattr(model_setup.urllib.request, "urlopen", refuse)
    options = client(load_settings()).get("/settings/model/lmstudio?lm_url=http://x:1234/v1").text
    assert "Couldn't reach http://x:1234/v1" in options


def test_installing_a_builtin_model_runs_as_a_job(monkeypatch: pytest.MonkeyPatch) -> None:
    from churchclips.builtin import install

    calls: list[str] = []

    def fake_server(models_dir, catalog, build, progress=None):  # type: ignore[no-untyped-def]
        calls.append(f"server {build}")
        return models_dir / "llama-server"

    def fake_model(models_dir, model, progress=None):  # type: ignore[no-untyped-def]
        progress(1, 2)
        calls.append(f"model {model.id}")
        return models_dir / "m.gguf"

    monkeypatch.setattr(install, "install_server", fake_server)
    monkeypatch.setattr(install, "install_model", fake_model)
    s = load_settings()
    s = s.model_copy(
        update={
            "llm": s.llm.model_copy(
                update={"builtin": s.llm.builtin.model_copy(update={"server_build": "macos-arm64"})}
            )
        }
    )
    c = client(s)
    c.post("/settings/model/install/gemma-4-e4b")
    job = wait(c, "install", "gemma-4-e4b")
    assert job.status == "done", job.message
    assert calls == ["server macos-arm64", "model gemma-4-e4b"]
    assert "installed" in job.message


def test_settings_page_shows_model_choices() -> None:
    page = client(load_settings()).get("/settings").text
    assert "The model that finds clips" in page
    assert 'value="builtin"' in page and 'value="openai_compatible"' in page
    assert "ant auth login" in page  # Claude sign-in is done in Terminal; no keys stored


# --- the app window ------------------------------------------------------------------------


def test_app_server_listens_only_on_this_computer() -> None:
    from churchclips import desktop

    config = desktop.server_config(load_settings())
    assert config.host == "127.0.0.1"
    assert 1024 < config.port < 65536
    assert "webview" not in sys.modules  # the window library is only loaded by the app
