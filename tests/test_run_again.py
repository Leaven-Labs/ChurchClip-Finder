"""Run again with any model that is ready: the picker, and the run it starts."""

from __future__ import annotations

import itertools
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from churchclips.builtin.catalog import load_catalog
from churchclips.builtin.install import Installed
from churchclips.core.database import make_engine, make_session_factory, upgrade_database
from churchclips.core.settings import Settings
from churchclips.web import model_choices
from churchclips.web.app import create_app
from churchclips.web.jobs import Job
from churchclips.web.model_choices import ModelChoice, ready_choices
from churchclips.web.model_status import ServerModel
from tests.board_fixture import add_run, make_sermon

HASHES = itertools.count(1)
KEY = "sk-test-value-that-must-not-appear"


def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), base_url="http://127.0.0.1")


def built_in() -> list[Installed]:
    models = load_catalog().models[:2]
    return [Installed(m, Path("x"), m.size_gb) for m in models]


@pytest.fixture
def everything_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_choices, "installed_models", lambda *a, **k: built_in())
    monkeypatch.setattr(
        model_choices,
        "lmstudio_models",
        lambda *a, **k: [ServerModel("qwen/qwen3-8b:2", True), ServerModel("llama-3", False)],
    )
    monkeypatch.setattr(model_choices, "find_ant", lambda: Path("ant"))
    monkeypatch.setattr(model_choices, "claude_signed_in", lambda ant: True)


def nothing_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_choices, "installed_models", lambda *a, **k: [])

    def down(*a: object, **k: object) -> list[ServerModel]:
        raise OSError("Nothing answered.")

    monkeypatch.setattr(model_choices, "lmstudio_models", down)
    monkeypatch.setattr(model_choices, "find_ant", lambda: None)
    monkeypatch.setattr(model_choices, "claude_signed_in", lambda ant: None)


def seed(settings: Settings, runs: list[tuple[str, str, float | None]] | None = None) -> int:
    """A sermon with finished runs, oldest first: (provider, model, estimated cost)."""
    upgrade_database(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            sermon = make_sermon(session)
            sermon.file_hash = f"{next(HASHES):064x}"
            for provider, model, cost in runs or [("recorded", "old", None)]:
                run = add_run(session, sermon, [(4, 9, 1, "proposed")], model=model)
                run.provider, run.estimated_cost = provider, cost
            return sermon.id
    finally:
        engine.dispose()


def wait(c: TestClient, sermon_id: int) -> Job:
    jobs = c.app.state.jobs  # type: ignore[attr-defined]
    for _ in range(200):
        job = jobs.find("find", str(sermon_id))
        if job is not None and job.status != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("job didn't finish")


def test_every_ready_model_is_listed_in_order(settings: Settings, everything_ready: None) -> None:
    choices = ready_choices(settings)
    names = [m.model.name for m in built_in()]
    assert [(c.provider, c.label, c.where) for c in choices] == [
        ("builtin", names[0], "on this computer"),
        ("builtin", names[1], "on this computer"),
        ("openai_compatible", "qwen/qwen3-8b:2", "on this computer"),
        ("openai_compatible", "llama-3", "on this computer"),
        (
            "anthropic",
            settings.llm.anthropic.model,
            "sends the transcript's text to Anthropic",
        ),
    ]
    assert choices[2].id == "openai_compatible:qwen/qwen3-8b:2"  # ids keep colons and slashes
    assert choices[2].model == "qwen/qwen3-8b:2"


def test_lm_studio_on_another_computer_is_on_your_network(
    settings: Settings, everything_ready: None
) -> None:
    lm = settings.llm.openai_compatible.model_copy(update={"base_url": "http://192.0.2.10:1234/v1"})
    s = settings.model_copy(
        update={"llm": settings.llm.model_copy(update={"openai_compatible": lm})}
    )
    wheres = {c.where for c in ready_choices(s) if c.provider == "openai_compatible"}
    assert wheres == {"on your network"}
    for host in ("localhost", "127.0.0.1", "[::1]"):
        lm = lm.model_copy(update={"base_url": f"http://{host}:1234/v1"})
        s = settings.model_copy(
            update={"llm": settings.llm.model_copy(update={"openai_compatible": lm})}
        )
        assert {c.where for c in ready_choices(s) if c.provider == "openai_compatible"} == {
            "on this computer"
        }


def test_lm_studio_down_leaves_the_others(
    settings: Settings, everything_ready: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*a: object, **k: object) -> list[ServerModel]:
        raise OSError("Nothing answered.")

    monkeypatch.setattr(model_choices, "lmstudio_models", down)
    assert {c.provider for c in ready_choices(settings)} == {"builtin", "anthropic"}


def test_lm_studio_is_asked_with_a_two_second_timeout(
    settings: Settings, everything_ready: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[float] = []

    def fake(url: str, timeout: float = 3.0) -> list[ServerModel]:
        seen.append(timeout)
        return []

    monkeypatch.setattr(model_choices, "lmstudio_models", fake)
    ready_choices(settings)
    assert seen == [2.0]


def test_claude_needs_a_sign_in_or_the_key_variable(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    nothing_ready(monkeypatch)
    assert ready_choices(settings) == []
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    assert [c.provider for c in ready_choices(settings)] == ["anthropic"]
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setattr(model_choices, "find_ant", lambda: Path("ant"))
    monkeypatch.setattr(model_choices, "claude_signed_in", lambda ant: True)
    assert [c.provider for c in ready_choices(settings)] == ["anthropic"]


def test_the_key_value_is_nowhere_in_the_page(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    nothing_ready(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    sermon_id = seed(settings)
    page = client(settings).get(f"/sermons/{sermon_id}/run-again").text
    assert "Anthropic" in page and KEY not in page


def test_the_picker_says_what_stays_and_what_to_expect(
    settings: Settings, everything_ready: None
) -> None:
    sermon_id = seed(settings)
    page = client(settings).get(f"/sermons/{sermon_id}/run-again").text
    assert "Your earlier clips and decisions stay." in page
    assert "Each run reads the sermon fresh, so expect some of the same clips and some new" in page
    assert "on your network" not in page and "on this computer" in page
    assert "sends the transcript&#39;s text to Anthropic" in page


def selected(page: str) -> str:
    """The label of the one checked radio."""
    labels = [part.split("</label>")[0] for part in page.split("<label")[1:]]
    (label,) = [x for x in labels if " checked" in x]
    return label


def test_newest_runs_model_is_preselected(settings: Settings, everything_ready: None) -> None:
    sermon_id = seed(
        settings,
        [("anthropic", settings.llm.anthropic.model, 0.04), ("openai_compatible", "llama-3", None)],
    )
    page = client(settings).get(f"/sermons/{sermon_id}/run-again").text
    chosen = selected(page)
    assert 'value="openai_compatible:llama-3"' in chosen and "used last time" in chosen
    assert page.count("used last time") == 1


def test_settings_model_is_preselected_without_a_run_to_match(
    settings: Settings, everything_ready: None
) -> None:
    sermon_id = seed(settings, [("recorded", "gone", None)])
    chosen = selected(client(settings).get(f"/sermons/{sermon_id}/run-again").text)
    assert f'value="anthropic:{settings.llm.anthropic.model}"' in chosen
    assert "used last time" not in chosen


def test_first_choice_is_preselected_when_the_settings_model_isnt_ready(
    settings: Settings, everything_ready: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(model_choices, "claude_signed_in", lambda ant: False)
    sermon_id = seed(settings, [("recorded", "gone", None)])
    chosen = selected(client(settings).get(f"/sermons/{sermon_id}/run-again").text)
    assert f'value="builtin:{built_in()[0].model.id}"' in chosen


def test_cost_is_shown_only_for_a_claude_run_that_has_one(
    settings: Settings, everything_ready: None
) -> None:
    model = settings.llm.anthropic.model
    c = client(settings)
    page = c.get(f"/sermons/{seed(settings, [('anthropic', model, 0.0412)])}/run-again").text
    assert "about $0.04 last time" in page
    assert "last time" not in c.get(
        f"/sermons/{seed(settings, [('anthropic', model, None)])}/run-again"
    ).text.replace("used last time", "")
    cheap = c.get(f"/sermons/{seed(settings, [('anthropic', model, 0.004)])}/run-again").text
    assert "less than $0.01 last time" in cheap
    other = seed(settings, [("anthropic", "claude-other", 0.5), ("recorded", "x", None)])
    assert "$0.50" not in c.get(f"/sermons/{other}/run-again").text  # not this model
    local = seed(settings, [("openai_compatible", "llama-3", 0.9)])
    assert "$0.90" not in c.get(f"/sermons/{local}/run-again").text  # Claude only


def test_names_from_the_network_are_escaped(
    settings: Settings, everything_ready: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        model_choices,
        "lmstudio_models",
        lambda *a, **k: [ServerModel('<script>x()</script>"', None)],
    )
    sermon_id = seed(settings)
    page = client(settings).get(f"/sermons/{sermon_id}/run-again").text
    assert "<script>x()" not in page and "&lt;script&gt;" in page


def test_no_ready_models_links_to_settings(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    nothing_ready(monkeypatch)
    sermon_id = seed(settings)
    page = client(settings).get(f"/sermons/{sermon_id}/run-again").text
    assert 'href="/settings/models"' in page
    assert "Run again</button>" not in page and 'name="choice"' not in page


def test_the_review_page_offers_the_picker_not_a_stale_one(
    settings: Settings, everything_ready: None
) -> None:
    sermon_id = seed(settings)
    page = client(settings).get(f"/sermons/{sermon_id}").text
    assert f'hx-get="/sermons/{sermon_id}/run-again"' in page
    assert "Looking for models" in page
    assert "Find clips again" not in page


def test_each_choice_is_a_radio_with_its_notice_in_its_own_label(
    settings: Settings, everything_ready: None
) -> None:
    sermon_id = seed(settings)
    page = client(settings).get(f"/sermons/{sermon_id}/run-again").text
    assert "<select" not in page
    assert page.count('type="radio" name="choice"') == 5
    claude = next(
        p.split("</label>")[0] for p in page.split("<label")[1:] if 'value="anthropic:' in p
    )
    assert "sends the transcript&#39;s text to Anthropic" in claude
    assert page.count(" checked") == 1


def post_choice(settings: Settings, monkeypatch: pytest.MonkeyPatch, choice: str):  # type: ignore[no-untyped-def]
    from churchclips.web.routes import add

    calls: list[tuple[object, ...]] = []

    def fake_find(settings, sessions, sermon_id, job, name, start=0.0, choice=None):  # type: ignore[no-untyped-def]
        calls.append((sermon_id, choice))
        job.message = "3 clips found."

    monkeypatch.setattr(add, "find_clips", fake_find)
    sermon_id = seed(settings)
    c = client(settings)
    response = c.post(f"/sermons/{sermon_id}/find", data={"choice": choice})
    return c, sermon_id, response, calls


def test_posting_a_choice_runs_that_model_and_leaves_settings_alone(
    settings: Settings, everything_ready: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = tmp_path / "churchclips.toml"
    config.write_text("[clips]\nmax_seconds = 45\n", encoding="utf-8")
    before = config.read_bytes()
    c, sermon_id, response, calls = post_choice(
        settings, monkeypatch, "openai_compatible:qwen/qwen3-8b:2"
    )
    assert response.status_code == 200
    assert wait(c, sermon_id).status == "done"
    ((_, choice),) = calls
    assert (choice.provider, choice.model) == ("openai_compatible", "qwen/qwen3-8b:2")
    assert c.app.state.settings == settings  # type: ignore[attr-defined]
    assert config.read_bytes() == before


def test_find_clips_asks_for_the_chosen_provider(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from churchclips import llm
    from churchclips.web.routes import add

    asked: list[tuple[object, ...]] = []

    class Stop(Exception):
        pass

    def fake_get_provider(*args: object) -> None:
        asked.append(args)
        raise llm.LLMError("stop here")

    monkeypatch.setattr(llm, "get_provider", fake_get_provider)
    choice = ModelChoice("anthropic:m", "anthropic", "m", "m", "somewhere")
    with pytest.raises(add.NoModelError):
        add.find_clips(settings, None, 1, Job(1, "find", "1"), "S", choice=choice)
    with pytest.raises(add.NoModelError):
        add.find_clips(settings, None, 1, Job(1, "find", "1"), "S")
    assert asked == [(settings, "anthropic", "m"), (settings,)]


def test_a_choice_that_is_not_ready_starts_nothing(
    settings: Settings, everything_ready: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    c, sermon_id, response, calls = post_choice(settings, monkeypatch, "builtin:not-installed")
    assert "That model isn&#39;t ready any more. Choose another." in response.text
    assert 'name="choice"' in response.text  # the picker is back
    assert c.app.state.jobs.find("find", str(sermon_id)) is None  # type: ignore[attr-defined]
    assert calls == []


def test_the_choice_is_matched_by_exact_id(
    settings: Settings, everything_ready: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    for bad in ("openai_compatible:qwen/qwen3-8b", "openai_compatible:", ":", "anthropic"):
        _c, _id, response, calls = post_choice(settings, monkeypatch, bad)
        assert calls == [] and "isn&#39;t ready any more" in response.text


def test_an_empty_choice_uses_the_settings_model(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    c, sermon_id, _response, calls = post_choice(settings, monkeypatch, "")
    assert wait(c, sermon_id).status == "done"
    assert calls == [(sermon_id, None)]


def test_a_search_in_progress_shows_its_progress_and_isnt_doubled(
    settings: Settings, everything_ready: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from churchclips.web.routes import add

    started: list[object] = []
    sermon_id = seed(settings)
    c = client(settings)
    release: list[int] = []

    def slow(settings, sessions, sermon_id, job, name, start=0.0, choice=None):  # type: ignore[no-untyped-def]
        started.append(choice)
        job.message = "Step 1 of 3"
        while not release:
            time.sleep(0.01)

    monkeypatch.setattr(add, "find_clips", slow)
    first = c.post(
        f"/sermons/{sermon_id}/find", data={"choice": f"anthropic:{settings.llm.anthropic.model}"}
    )
    for _ in range(200):
        if started:
            break
        time.sleep(0.01)
    picker = c.get(f"/sermons/{sermon_id}/run-again").text
    page = c.get(f"/sermons/{sermon_id}").text
    again = c.post(f"/sermons/{sermon_id}/find", data={"choice": "builtin:whatever"})
    for text in (first.text, picker, page, again.text):
        assert "Working…" in text and 'name="choice"' not in text
    for text in (first.text, picker, again.text):  # exactly one element polls, and not for models
        assert text.count("hx-trigger") == 1
        assert f'hx-get="/sermons/{sermon_id}/run-again/progress"' in text
    release.append(1)
    wait(c, sermon_id)
    assert len(started) == 1


def test_a_poll_never_looks_for_models_and_stops_when_finished(
    settings: Settings, everything_ready: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from churchclips.web.routes import add

    def finish(settings, sessions, sermon_id, job, name, start=0.0, choice=None):  # type: ignore[no-untyped-def]
        job.message = "3 clips found."
        job.link, job.link_label = f"/sermons/{sermon_id}", "Review the clips"

    monkeypatch.setattr(add, "find_clips", finish)
    sermon_id = seed(settings)
    c = client(settings)
    c.post(
        f"/sermons/{sermon_id}/find", data={"choice": f"anthropic:{settings.llm.anthropic.model}"}
    )
    wait(c, sermon_id)

    def boom(*a: object, **k: object) -> None:
        raise AssertionError("a poll must not look for models")

    monkeypatch.setattr(model_choices, "installed_models", boom)
    monkeypatch.setattr(model_choices, "lmstudio_models", boom)
    monkeypatch.setattr(model_choices, "claude_signed_in", boom)
    poll = c.get(f"/sermons/{sermon_id}/run-again/progress")
    assert poll.status_code == 200
    assert "3 clips found." in poll.text and "Review the clips" in poll.text
    assert "hx-trigger" not in poll.text and "HX-Refresh" not in poll.headers
    assert f'hx-get="/sermons/{sermon_id}/run-again"' in poll.text  # the Run again button
    assert "Run again" in poll.text and "Looking for models" in poll.text


def test_a_failed_job_shows_its_message_with_the_picker(
    settings: Settings, everything_ready: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from churchclips.web.routes import add

    def fails(*a: object, **k: object) -> None:
        raise RuntimeError("The finder stopped: the model's answer was not valid.")

    monkeypatch.setattr(add, "find_clips", fails)
    sermon_id = seed(settings)
    c = client(settings)
    c.post(
        f"/sermons/{sermon_id}/find", data={"choice": f"anthropic:{settings.llm.anthropic.model}"}
    )
    wait(c, sermon_id)
    picker = c.get(f"/sermons/{sermon_id}/run-again")
    assert "The finder stopped" in picker.text and 'name="choice"' in picker.text
    assert "hx-trigger" not in picker.text and "HX-Refresh" not in picker.headers
    poll = c.get(f"/sermons/{sermon_id}/run-again/progress")  # a late poll: the message, no polling
    assert "The finder stopped" in poll.text and "hx-trigger" not in poll.text
    assert "Run again" in poll.text and 'name="choice"' not in poll.text
    page = c.get(f"/sermons/{sermon_id}").text
    assert "The finder stopped" in page and f'hx-get="/sermons/{sermon_id}/run-again"' in page


def test_unknown_sermon_is_not_found(settings: Settings) -> None:
    upgrade_database(settings)
    assert client(settings).get("/sermons/99/run-again").status_code == 404


LINE = (
    "With Claude, up to 4 clips you approved and 2 you rejected on other sermons "
    "are sent as examples too."
)


def learning_client(settings: Settings, learning: bool) -> TestClient:
    from churchclips.core.settings import FinderSettings

    finder = settings.finder.model_copy(
        update={"learn_from_decisions": learning, "examples_approved": 4, "examples_rejected": 2}
    )
    assert isinstance(finder, FinderSettings)
    return client(settings.model_copy(update={"finder": finder}))


@pytest.mark.parametrize("learning", [True, False])
def test_the_picker_says_examples_go_to_claude_only_with_learning_and_a_claude_choice(
    settings: Settings, everything_ready: None, monkeypatch: pytest.MonkeyPatch, learning: bool
) -> None:
    sermon_id = seed(settings)
    with_claude = learning_client(settings, learning).get(f"/sermons/{sermon_id}/run-again").text
    assert (LINE in with_claude) == learning
    monkeypatch.setattr(model_choices, "find_ant", lambda: None)
    monkeypatch.setattr(model_choices, "claude_signed_in", lambda ant: None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    without = learning_client(settings, learning).get(f"/sermons/{sermon_id}/run-again").text
    assert "Anthropic" not in without and LINE not in without
    assert 'name="choice"' in without  # the other models are still offered


@pytest.mark.parametrize("learning", [True, False])
def test_the_models_page_adds_the_examples_line_when_learning_is_on(
    settings: Settings, everything_ready: None, learning: bool
) -> None:
    page = learning_client(settings, learning).get("/settings/models").text
    assert (LINE in page) == learning
    assert "Only the transcript's text is sent" in page  # the old line stays


@pytest.mark.parametrize("learning", [True, False])
def test_the_settings_and_sermon_pages_say_what_is_sent(
    settings: Settings, everything_ready: None, learning: bool
) -> None:
    sent = "up to 4 clips you approved, and 2 you rejected with your reasons, are sent"
    c = learning_client(
        settings.model_copy(
            update={"llm": settings.llm.model_copy(update={"provider": "anthropic"})}
        ),
        learning,
    )
    for url in ("/sermons", "/settings"):
        page = c.get(url).text
        assert "Your decisions are kept on this computer." in page
        assert (sent in page) == learning
