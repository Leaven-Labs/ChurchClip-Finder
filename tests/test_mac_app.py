from __future__ import annotations

import io
import itertools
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
    assert 'href="/"' in client(load_settings()).get("/sermons").text  # button on the list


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
    assert "No model is ready" in job.message and job.needs_model  # links to AI models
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
    from churchclips.web import model_status

    body = {"data": [{"id": "qwen4-35b"}, {"id": "text-embedding-x"}, {"id": "gemma-4"}]}

    class Response(io.BytesIO):
        def __enter__(self):  # type: ignore[no-untyped-def]
            return self

        def __exit__(self, *a):  # type: ignore[no-untyped-def]
            return False

    monkeypatch.setattr(
        model_status.urllib.request,
        "urlopen",
        lambda url, timeout: Response(json.dumps(body).encode()),
    )
    options = client(load_settings()).get("/settings/model/lmstudio?lm_url=http://x:1234/v1").text
    assert "qwen4-35b" in options and "gemma-4" in options
    assert "embedding" not in options  # embedding models can't find clips


def test_lm_studio_unreachable_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    from churchclips.web import model_status

    def refuse(url, timeout):  # type: ignore[no-untyped-def]
        raise OSError("Connection refused")

    monkeypatch.setattr(model_status.urllib.request, "urlopen", refuse)
    options = client(load_settings()).get("/settings/model/lmstudio?lm_url=http://x:1234/v1").text
    assert "Nothing answered at http://x:1234/v1" in options  # refused: is the server on?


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


def test_ai_models_page_offers_each_provider() -> None:
    page = client(load_settings()).get("/settings/models").text
    assert 'class="tabs"' in page and "Finding clips with" in page  # the Settings submenu
    for provider in ('value="builtin"', 'value="openai_compatible"', 'value="anthropic"'):
        assert provider in page
    assert "Anthropic Console" in page  # Claude through a Console sign-in; no keys stored
    assert 'href="/settings/models" class="on' in page  # the sidebar shows where you are


def test_settings_page_links_to_ai_models() -> None:
    page = client(load_settings()).get("/settings").text
    assert "AI model:" in page and 'href="/settings/models"' in page


def test_claude_status_never_reads_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from churchclips.web import model_status

    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    s = load_settings()
    s = s.model_copy(update={"llm": s.llm.model_copy(update={"provider": "anthropic"})})
    st = model_status.status(s)
    assert st.ready and "not-a-real-key" not in st.detail
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setattr(model_status, "find_ant", lambda: None)
    st = model_status.status(s)
    assert not st.ready and "ant" in st.detail


def test_find_clips_for_a_sermon_already_added(monkeypatch: pytest.MonkeyPatch) -> None:
    from churchclips.web.routes import add

    seen: list[int] = []

    def fake_find(settings, sessions, sermon_id, job, name):  # type: ignore[no-untyped-def]
        seen.append(sermon_id)
        job.message = "3 clips found."

    monkeypatch.setattr(add, "find_clips", fake_find)
    c = client(load_settings())
    assert c.post("/sermons/99/find").status_code == 404  # no such sermon
    from churchclips.core.models import Sermon

    with c.app.state.sessions() as session:  # type: ignore[attr-defined]
        session.add(
            Sermon(
                title="A",
                source_path="/x/a.mp4",
                file_hash="h" * 64,
                file_size=1,
                duration_seconds=60.0,
            )
        )
        session.commit()
        sermon_id = session.query(Sermon).one().id
    c.post(f"/sermons/{sermon_id}/find")
    job = wait(c, "find", str(sermon_id))
    assert job.status == "done" and seen == [sermon_id]


# --- the app window ------------------------------------------------------------------------


def test_app_server_listens_only_on_this_computer() -> None:
    from churchclips import desktop

    config = desktop.server_config(load_settings())
    assert config.host == "127.0.0.1"
    assert 1024 < config.port < 65536
    assert config.log_config is None  # no console logging: Windows' windowed app has no console
    assert "webview" not in sys.modules  # the window library is only loaded by the app


def test_a_retry_shows_the_latest_job() -> None:
    from churchclips.web.jobs import Jobs

    jobs = Jobs()

    def fail(job: Job) -> None:
        raise RuntimeError("first try")

    first = jobs.start("find", "1", fail)
    for _ in range(100):
        if first.status != "running":
            break
        time.sleep(0.01)
    second = jobs.start("find", "1", lambda job: None)
    assert second is not first
    assert jobs.find("find", "1") is second


def test_dropped_videos_are_picked_out_of_a_drop_event() -> None:
    from churchclips.desktop import dropped_videos

    event = {
        "dataTransfer": {
            "files": [
                {"name": "a.MOV", "pywebviewFullPath": "/Users/x/Movies/a.MOV"},
                {"name": "notes.txt", "pywebviewFullPath": "/Users/x/notes.txt"},
                {"name": "b.mp4"},  # no full path: not from Finder
            ]
        }
    }
    assert dropped_videos(event) == ["/Users/x/Movies/a.MOV"]
    assert dropped_videos({}) == []


def test_pages_accept_a_dropped_video() -> None:
    c = client(load_settings())
    add = c.get("/sermons/new").text
    assert "Drag a sermon video here" in add and 'id="add-jobs"' in add
    assert 'id="drop-overlay"' in c.get("/").text  # anywhere in the window
    assert "churchclipsDropped" in c.get("/static/drop.js").text


@pytest.mark.skipif(sys.platform == "win32", reason="process checks are POSIX-only")
def test_servers_left_by_a_closed_app_are_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from churchclips.builtin import server

    registry = tmp_path / "llama-server-pids.json"
    registry.write_text(
        json.dumps([{"pid": 111, "owner": 999}, {"pid": 222, "owner": 1}]), encoding="utf-8"
    )
    alive = {111, 222, 1}  # owner 999 is gone; owner 1 is still running
    monkeypatch.setattr(server, "_alive", lambda pid: pid in alive)
    monkeypatch.setattr(server, "_is_llama_server", lambda pid: True)
    killed: list[int] = []
    monkeypatch.setattr(server.os, "kill", lambda pid, sig: killed.append(pid))
    assert server.reap_orphans(registry) == [111]
    assert killed == [111]
    assert json.loads(registry.read_text(encoding="utf-8")) == [{"pid": 222, "owner": 1}]


def test_each_step_shows_how_long_it_has_run() -> None:
    from churchclips.web.jobs import Job, running_for, step

    job = Job(1, "find", "1", message="A: Reading the whole sermon (1 of 3)")
    job.stage_since -= 185
    assert running_for(job) == "3 min 05 s"
    step(job, "A: Reading the whole sermon (1 of 3)")  # same step: the clock keeps going
    assert running_for(job) == "3 min 05 s"
    step(job, "A: Proposing clips (2 of 3)")
    assert running_for(job).endswith(" s") and "min" not in running_for(job)


def test_the_page_api_exposes_only_its_methods() -> None:
    """pywebview hands every public attribute of the API object to the page and walks
    into it on each page load; the window must stay private."""
    import inspect

    from churchclips.desktop import Api

    api = Api()
    api._window = object()
    public = [n for n in dir(api) if not n.startswith("_")]
    assert public == ["choose_video"]
    assert all(inspect.ismethod(getattr(api, n)) for n in public)


def test_the_bar_eases_through_a_step_and_jumps_at_its_end() -> None:
    from churchclips.web.jobs import Job, shown_progress, step

    job = Job(1, "find", "1")
    step(job, "A: Reading the whole sermon (1 of 3)", 0.4, 0.58, 180)
    assert shown_progress(job) == pytest.approx(0.4, abs=0.001)  # exact at the step's start
    job.stage_since -= 180  # one usual step length later: well along, not at the end
    middle = shown_progress(job)
    assert 0.48 < middle < 0.58
    job.stage_since -= 3600  # far past: still short of the next step's start
    assert shown_progress(job) < 0.58
    step(job, "A: Proposing clips (2 of 3)", 0.58, 0.85, 300)
    assert shown_progress(job) == pytest.approx(0.58, abs=0.001)
    job.status = "done"
    assert shown_progress(job) == 1.0


def test_adding_maps_transcribing_then_finding_onto_one_bar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from churchclips.web.jobs import Job
    from churchclips.web.routes import add

    seen: list[tuple[float, float]] = []

    job = Job(1, "add", "x")
    # the finder's own 0-1 steps land on the bar's last 60% after transcribing
    width = 1.0 - add.TRANSCRIBE_SHARE
    for a, b in ((0.0, 0.3), (0.3, 0.75), (0.75, 1.0)):
        from churchclips.web.jobs import step

        step(
            job, f"step {a}", add.TRANSCRIBE_SHARE + width * a, add.TRANSCRIBE_SHARE + width * b, 60
        )
        seen.append(job.span[:2])  # type: ignore[index]
    assert seen[0][0] == pytest.approx(0.4) and seen[-1][1] == pytest.approx(1.0)
    assert all(earlier[1] == pytest.approx(later[0]) for earlier, later in itertools.pairwise(seen))


@pytest.mark.parametrize(
    ("typed", "url"),
    [
        ("192.0.2.10:1234", "http://192.0.2.10:1234/v1"),
        ("192.0.2.10:1234/v1", "http://192.0.2.10:1234/v1"),
        (" http://192.0.2.10:1234/v1/ ", "http://192.0.2.10:1234/v1"),
        ("localhost:1234/", "http://localhost:1234/v1"),
        ("https://lm.example.org/v1", "https://lm.example.org/v1"),
    ],
)
def test_server_addresses_are_accepted_as_typed(typed: str, url: str) -> None:
    from churchclips.web.model_status import normalize_base_url

    assert normalize_base_url(typed) == url


def test_loaded_lm_studio_models_come_first(monkeypatch: pytest.MonkeyPatch) -> None:
    from churchclips.web import model_status

    answers = {
        "http://x:1234/v1/models": {"data": [{"id": "a"}, {"id": "qwen4"}, {"id": "nomic-embed"}]},
        "http://x:1234/api/v0/models": {
            "data": [{"id": "a", "state": "not-loaded"}, {"id": "qwen4", "state": "loaded"}]
        },
    }
    monkeypatch.setattr(model_status, "_get_json", lambda url, timeout: answers[url])
    models = model_status.lmstudio_models("x:1234")
    assert [(m.id, m.loaded) for m in models] == [("qwen4", True), ("a", False)]


def test_unreachable_reasons_are_plain(monkeypatch: pytest.MonkeyPatch) -> None:
    from churchclips.web.model_status import unreachable_reason

    url = "http://192.0.2.10:1234/v1"
    assert "start the server" in unreachable_reason(url, OSError("[Errno 61] Connection refused"))
    monkeypatch.setattr(sys, "platform", "darwin")
    assert "Local Network" in unreachable_reason(url, OSError("[Errno 65] No route to host"))


def test_media_foundation_is_used_only_where_it_works(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_encoders(monkeypatch, "h264_mf", "libopenh264", "aac")
    encoders.encoder_works.cache_clear()
    monkeypatch.setattr(encoders, "encoder_works", lambda ffmpeg, name: True)
    assert encoders.h264_args(Path("C:/app/ffmpeg.exe"))[:2] == ["-c:v", "h264_mf"]
    monkeypatch.setattr(encoders, "encoder_works", lambda ffmpeg, name: False)  # an "N" edition
    assert encoders.h264_args(Path("C:/app/ffmpeg.exe"))[:2] == ["-c:v", "libopenh264"]


# --- YouTube in the app ---------------------------------------------------------------------


def selftested(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[bool, str]:
    from churchclips import desktop

    monkeypatch.setattr(encoders, "available_encoders", lambda ffmpeg: {"libx264"})
    lines: list[str] = []
    ok = desktop.selftest(load_settings(), lines.append)
    return ok, "\n".join(lines)


def test_the_selftest_covers_youtube(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from churchclips.youtube.vault import Vault

    monkeypatch.setattr(Vault, "available", lambda self: "")
    _, said = selftested(tmp_path, monkeypatch)
    assert "page /settings/youtube = 200" in said
    assert f"keychain = {Vault().where()}" in said


@pytest.mark.parametrize("frozen", [True, False])
def test_an_app_without_a_keychain_fails_its_selftest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, frozen: bool
) -> None:
    from churchclips.youtube.vault import Vault

    monkeypatch.setattr(Vault, "available", lambda self: "There is no keychain.")
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")  # leaves out the speech model's checks
    ok, said = selftested(tmp_path, monkeypatch)
    assert ("FAIL: keychain: There is no keychain." in said) is frozen
    assert not (frozen and ok)


def test_closing_asks_only_while_a_video_is_being_sent() -> None:
    from types import SimpleNamespace

    from churchclips.desktop import CLOSING_WORDS, ask_before_closing

    handlers: list = []

    class Closing:
        def __iadd__(self, handler):  # type: ignore[no-untyped-def]
            handlers.append(handler)
            return self

    going = [True]
    window = SimpleNamespace(events=SimpleNamespace(closing=Closing()), confirm_close=False)
    ask_before_closing(window, SimpleNamespace(busy=lambda: going[0]))
    assert handlers[0]() is not False and window.confirm_close is True
    going[0] = False
    assert handlers[0]() is not False and window.confirm_close is False
    assert CLOSING_WORDS["global.quitConfirmation"] == (
        "A video is still being sent to YouTube. Close anyway?"
    )
