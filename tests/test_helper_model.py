"""The helper model: downloaded where it is used, optional, and only for long answers."""

from __future__ import annotations

from pathlib import Path

import pytest

from churchclips.builtin import install as install_mod
from churchclips.builtin.catalog import CatalogModel, load_catalog
from churchclips.builtin.install import helper_path, install_helper, lacks_helper, model_path
from churchclips.builtin.server import BuiltinServer, ServerError
from churchclips.core.settings import Settings, settings_from_dict
from churchclips.llm import LLMRequest
from churchclips.llm.builtin import Builtin
from churchclips.llm.openai_compatible import Local

MAC = "macos-arm64"


def e4b() -> CatalogModel:
    model = load_catalog().model("gemma-4-e4b")
    assert model is not None and model.helper is not None
    return model


def put(path: Path, sha256: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"weights")
    path.with_name(path.name + ".sha256").write_text(sha256)


def put_model(models_dir: Path, helper: bool) -> None:
    model = e4b()
    put(model_path(models_dir, model), model.sha256)
    if helper:
        assert model.helper is not None
        put(models_dir / model.id / model.helper.filename, model.helper.sha256)


def test_helper_is_pinned_to_the_models_own_revision() -> None:
    model = e4b()
    assert model.helper is not None
    assert f"{model.repo}/resolve/{model.revision}/" in model.helper.url


def test_helper_is_offered_only_where_it_was_measured(tmp_path: Path) -> None:
    model = e4b()
    assert not lacks_helper(tmp_path, model, MAC)  # the model itself isn't installed
    put_model(tmp_path, helper=False)
    assert lacks_helper(tmp_path, model, MAC)
    assert not lacks_helper(tmp_path, model, "windows-x64-cuda")
    assert not lacks_helper(tmp_path, model, None)
    put_model(tmp_path, helper=True)
    assert not lacks_helper(tmp_path, model, MAC)


def test_install_helper_downloads_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def fake_download(item, dest, progress=None):  # type: ignore[no-untyped-def]
        asked.append(item.filename)
        put(dest, item.sha256)
        return dest

    monkeypatch.setattr(install_mod, "download", fake_download)
    put_model(tmp_path, helper=False)
    assert install_helper(tmp_path, e4b(), "linux-x64-cpu") is None and not asked
    assert install_helper(tmp_path, e4b(), MAC) == helper_path(tmp_path, e4b())
    install_helper(tmp_path, e4b(), MAC)
    assert asked == ["mtp-gemma-4-E4B-it-Q8_0.gguf"]


def provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, build: str = MAC, **builtin: object
) -> tuple[Builtin, list[tuple[int, bool]]]:
    """The provider with a server that only notes how it was started."""
    started: list[tuple[int, bool]] = []

    def start(self: BuiltinServer) -> str:
        started.append((self.parallel, self.helper is not None))
        return "http://127.0.0.1:1/v1"

    monkeypatch.setattr(BuiltinServer, "start", start)
    monkeypatch.setattr(Local, "complete", lambda self, request: request.purpose)
    monkeypatch.setattr("churchclips.llm.builtin.find_server", lambda *a: tmp_path / "server")
    settings: Settings = settings_from_dict(
        {
            "paths": {"data_dir": "data", "models_dir": "models"},
            "llm": {
                "provider": "builtin",
                "builtin": {"model": "gemma-4-e4b", "server_build": build, **builtin},
            },
        },
        base_dir=tmp_path,
    )
    return Builtin(settings), started


def ask_all(p: Builtin) -> None:
    for purpose in ("map", "candidates"):
        p.complete(LLMRequest(purpose, "", [], {}))
    for _ in range(3):
        p.complete(LLMRequest("coldread", "", [], {}, light=True))


def test_helper_for_long_answers_side_by_side_for_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put_model(tmp_path / "models", helper=True)
    p, started = provider(tmp_path, monkeypatch)
    ask_all(p)
    assert started == [(1, True), (8, False)]  # one restart, not one per call
    ask_all(p)  # the next sermon goes back
    assert started == [(1, True), (8, False)] * 2


def test_works_without_the_helper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put_model(tmp_path / "models", helper=False)
    p, started = provider(tmp_path, monkeypatch)
    ask_all(p)
    assert started == [(1, False), (8, False)]


def test_unmeasured_computers_run_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put_model(tmp_path / "models", helper=True)
    p, started = provider(tmp_path, monkeypatch, build="windows-x64-cuda")
    assert p.parallel == 1
    ask_all(p)
    assert started == [(1, False)]
    p, _ = provider(tmp_path, monkeypatch, build="windows-x64-cuda", parallel=4)
    assert p.parallel == 4  # a person may choose it


def test_a_helper_that_wont_load_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put_model(tmp_path / "models", helper=True)
    p, _ = provider(tmp_path, monkeypatch)
    started: list[bool] = []

    def start(self: BuiltinServer) -> str:
        started.append(self.helper is not None)
        if self.helper is not None:
            raise ServerError("bad helper")
        return "http://127.0.0.1:1/v1"

    monkeypatch.setattr(BuiltinServer, "start", start)
    ask_all(p)
    ask_all(p)
    assert started[:2] == [True, False] and not any(started[2:])


def test_server_command_names_the_helper(tmp_path: Path) -> None:
    server = BuiltinServer(
        tmp_path / "s", tmp_path / "m.gguf", "m", context=4096, gpu_layers=0,
        reasoning_budget=-1, helper=tmp_path / "h.gguf", log_path=tmp_path / "l",
    )  # fmt: skip
    cmd = server.command()
    assert cmd[cmd.index("--model-draft") + 1] == str(tmp_path / "h.gguf")
    server.helper = None
    assert "--model-draft" not in server.command() and "--spec-type" not in server.command()


def test_a_running_job_refreshes_only_itself() -> None:
    """Inside a form with its own hx-target, the job would otherwise replace the page."""
    from churchclips.web.app import templates
    from churchclips.web.jobs import Job

    html = templates.get_template("partials/job.html").render(job=Job(1, "install", "m"))
    assert 'hx-get="/jobs/1"' in html and 'hx-target="this"' in html
