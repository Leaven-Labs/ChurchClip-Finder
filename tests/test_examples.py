from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from churchclips.cli import app
from churchclips.core.database import make_engine, make_session_factory, upgrade_database
from churchclips.core.models import CandidateRow, EvalRun, Run, Sermon, Transcript
from churchclips.core.models import Sentence as SentenceRow
from churchclips.core.settings import Settings
from churchclips.finder.examples import render_examples, select_examples
from churchclips.finder.llm_finder import LLMFinder
from churchclips.finder.service import run_and_store
from churchclips.segment import Sentence
from tests.finder_fixture import recorded, synthetic_sentences

runner = CliRunner()


def sentences_for(label: str) -> list[Sentence]:
    """The synthetic sermon with every sentence marked as belonging to ``label``."""
    return [
        Sentence(
            s.index, s.start, s.end, f"[{label}] {s.text}", s.pause_before, s.pause_after,
            s.first_word, s.last_word,
        )
        for s in synthetic_sentences()
    ]  # fmt: skip


def add_sermon(settings: Settings, label: str, file_hash: str) -> int:
    upgrade_database(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            sermon = Sermon(
                title=f"Sermon {label}",
                source_path=f"/{label}.mp4",
                file_hash=file_hash,
                file_size=1,
                duration_seconds=400.0,
            )
            sermon.transcripts.append(
                Transcript(
                    engine="fake",
                    model="fake",
                    settings={},
                    language="en",
                    words=[],
                    transcribe_seconds=1.0,
                    sentences=[
                        SentenceRow(
                            index=s.index,
                            start=s.start,
                            end=s.end,
                            text=s.text,
                            pause_before=s.pause_before,
                            pause_after=s.pause_after,
                            first_word=s.first_word,
                            last_word=s.last_word,
                        )
                        for s in sentences_for(label)
                    ],
                )
            )
            session.add(sermon)
            session.flush()
            sermon_id = sermon.id
        with make_session_factory(engine)() as session:
            sermon = session.get(Sermon, sermon_id)
            run_and_store(session, LLMFinder(settings, recorded()), sermon, shown=8)
        return sermon_id
    finally:
        engine.dispose()  # fmt: skip


def decide(settings: Settings, sermon_id: int, decisions: dict[tuple[int, int], str]) -> None:
    """Mark candidates of the sermon's newest run: 'approved' or 'rejected:<reason>'."""
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            run = session.scalars(
                select(Run).where(Run.sermon_id == sermon_id).order_by(Run.id.desc())
            ).first()
            assert run is not None
            for c in run.candidates:
                verdict = decisions.get((c.start_index, c.end_index))
                if verdict:
                    status, _, reason = verdict.partition(":")
                    c.status, c.decision_reason = status, reason or None
    finally:
        engine.dispose()


@pytest.fixture
def two_sermons(settings: Settings) -> tuple[int, int]:
    a = add_sermon(settings, "A", "aa" * 32)
    b = add_sermon(settings, "B", "bb" * 32)
    decide(settings, a, {(4, 9): "approved", (10, 15): "rejected:Weak opening"})
    decide(
        settings,
        b,
        {(27, 32): "approved", (56, 59): "approved", (26, 31): "rejected:Out of context"},
    )
    return a, b


def examples(settings: Settings, exclude: int, **limits: int):  # type: ignore[no-untyped-def]
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            return select_examples(session, exclude, **limits)
    finally:
        engine.dispose()


def test_never_from_the_sermon_being_scored(settings: Settings, two_sermons) -> None:  # type: ignore[no-untyped-def]
    a, b = two_sermons
    for_a = examples(settings, exclude=a)
    assert {e.sermon_id for e in for_a} == {b}
    assert all("[B]" in e.text and "[A]" not in e.text for e in for_a)
    assert {e.sermon_id for e in examples(settings, exclude=b)} == {a}


def test_limits_newest_first_and_reasons(settings: Settings, two_sermons) -> None:  # type: ignore[no-untyped-def]
    a, _ = two_sermons
    picked = examples(settings, exclude=a, approved=1, rejected=5)
    assert [(e.decision, e.reason) for e in picked] == [
        ("approved", ""),
        ("rejected", "Out of context"),
    ]
    assert picked[0].title in ("Go in grace", "Who is really welcome?")
    assert picked[0].seconds > 20


def test_nudged_range_text_is_used_and_duplicates_skipped(settings: Settings, two_sermons) -> None:  # type: ignore[no-untyped-def]
    a, b = two_sermons
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            c = session.scalars(
                select(CandidateRow)
                .join(Run)
                .where(Run.sermon_id == b, CandidateRow.start_index == 56)
            ).one()
            c.text = "[B] the nudged text"
    finally:
        engine.dispose()
    texts = [e.text for e in examples(settings, exclude=a)]
    assert "[B] the nudged text" in texts
    assert len(texts) == len(set(texts))


def test_render_examples() -> None:
    assert render_examples([]) == "<past_decisions>\n(none yet)\n</past_decisions>"


def test_v2_prompt_carries_other_sermons_decisions_only(settings: Settings, two_sermons) -> None:  # type: ignore[no-untyped-def]
    a, b = two_sermons
    provider = recorded()
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            sermon = session.get(Sermon, a)
            finder = LLMFinder(settings, provider, {"candidates": "v2"})
            stored = run_and_store(session, finder, sermon, shown=8)
            run = session.get(Run, stored.run_id)
            assert run is not None
            recorded_examples = run.settings["examples"]
    finally:
        engine.dispose()
    request = next(r for r in provider.asked if r.purpose == "candidates")
    task = request.blocks[1]
    block = task[task.index("<past_decisions>") : task.index("</past_decisions>")]
    assert "[B]" in block and "[A]" not in block  # never the scored sermon
    assert 'decision="REJECTED (Out of context)"' in block
    assert block.count('decision="APPROVED"') == 2
    assert {e["sermon"] for e in recorded_examples} == {b}
    assert run.prompt_versions["candidates"] == "v2"


def test_v1_prompt_has_no_examples(settings: Settings, two_sermons) -> None:  # type: ignore[no-untyped-def]
    provider = recorded()
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            run_and_store(
                session, LLMFinder(settings, provider), session.get(Sermon, two_sermons[0]), shown=8
            )
    finally:
        engine.dispose()
    request = next(r for r in provider.asked if r.purpose == "candidates")
    assert "<past_decisions>" not in request.blocks[1]


def test_v2_with_no_decisions_says_none_yet(settings: Settings) -> None:
    provider = recorded()
    LLMFinder(settings, provider, {"candidates": "v2"}).run(synthetic_sentences(), shown=8)
    request = next(r for r in provider.asked if r.purpose == "candidates")
    assert "<past_decisions>\n(none yet)\n</past_decisions>" in request.blocks[1]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--prompt", "candidates"], "NAME=VERSION"),
        (["--prompt", "nope=v1"], "No prompt named nope"),
        (["--prompt", "candidates=v99"], "candidates_v99.md"),
    ],
)
def test_prompt_option_errors(
    monkeypatch: pytest.MonkeyPatch, args: list[str], message: str
) -> None:
    monkeypatch.setattr("churchclips.llm.get_provider", lambda *a, **k: recorded())
    result = runner.invoke(app, ["find", "c" * 12, *args])
    assert result.exit_code == 2
    assert message in result.output


def test_eval_compare_reports_both_versions(
    settings: Settings,
    two_sermons,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,  # type: ignore[no-untyped-def]
) -> None:
    monkeypatch.setattr("churchclips.llm.get_provider", lambda *a, **k: recorded())
    golden = tmp_path / "golden"
    golden.mkdir()
    (golden / "a.yaml").write_text(
        f'sermon: "a"\nvideo_sha256: {"aa" * 6}\nclips:\n  - {{start: "0:23", end: "0:55"}}\n',
        encoding="utf-8",
    )
    result = runner.invoke(
        app, ["eval", str(golden), "--finder", "llm", "--compare", "candidates=v2"]
    )
    assert result.exit_code == 0, result.output
    assert "llm (candidates v1): found@8" in result.output
    assert "llm (candidates v2): found@8" in result.output
    report = Path(result.output.split("Comparison report: ")[1].strip()).read_text(encoding="utf-8")
    assert report.startswith("# Comparison: candidates v1 → v2")
    assert "| a | 1 | 1 | 1 | +0 |" in report
    assert "# A" in report and "# B" in report
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            runs = list(session.scalars(select(EvalRun).order_by(EvalRun.id)))
            assert [r.settings["finder"]["prompt_versions"]["candidates"] for r in runs] == [
                "v1",
                "v2",
            ]
            finder_runs = [r.results["_finder_runs"][0] for r in runs]
            v2_run = session.get(Run, finder_runs[1])
            assert v2_run is not None
            assert {e["sermon"] for e in v2_run.settings["examples"]} == {two_sermons[1]}
    finally:
        engine.dispose()


def test_prompt_needs_llm_finder(tmp_path: Path) -> None:
    (tmp_path / "g").mkdir()
    result = runner.invoke(app, ["eval", str(tmp_path / "g"), "--compare", "candidates=v2"])
    assert result.exit_code == 2 and "need --finder llm" in result.output


def test_candidates_v2_keeps_v1_unchanged() -> None:
    folder = Path(__file__).parents[1] / "src" / "churchclips" / "finder" / "prompts"
    v1 = (folder / "candidates_v1.md").read_text(encoding="utf-8")
    v2 = (folder / "candidates_v2.md").read_text(encoding="utf-8")
    assert "{examples}" in v2 and "{examples}" not in v1
    assert (
        v2.replace(v2[v2.index("This church's media team") : v2.index("{examples}") + 12], "") == v1
    )
    assert json.dumps(v1)  # still a valid prompt file


def test_learning_is_off_by_default_and_the_setting_switches_to_v2(settings: Settings) -> None:
    from churchclips.core.settings import settings_from_dict

    assert settings.finder.learn_from_decisions is False
    assert LLMFinder(settings, recorded()).versions["candidates"] == "v1"
    on = settings_from_dict(
        {"paths": {"data_dir": "data"}, "finder": {"learn_from_decisions": True}},
        base_dir=Path.cwd(),
    )
    finder = LLMFinder(on, recorded())
    assert finder.versions["candidates"] == "v2" and finder.uses_examples
    assert finder.describe()["learn_from_decisions"] is True
    # An explicit --prompt still wins, for testing.
    assert LLMFinder(on, recorded(), {"candidates": "v1"}).uses_examples is False


def test_pages_say_whether_learning_is_on(settings: Settings, two_sermons, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    from fastapi.testclient import TestClient

    from churchclips.core.settings import settings_from_dict
    from churchclips.web.app import create_app

    a, _ = two_sermons
    off = TestClient(create_app(settings), base_url="http://127.0.0.1")
    listing = off.get("/sermons").text
    assert "Learning from your decisions: off" in listing
    assert "Turn it on in Settings" in listing
    assert "Didn't use your past decisions" in off.get(f"/sermons/{a}").text

    on_settings = settings_from_dict(
        {"paths": {"data_dir": "data"}, "finder": {"learn_from_decisions": True}},
        base_dir=tmp_path,
    )
    engine = make_engine(on_settings)
    try:
        with make_session_factory(engine)() as session:
            run_and_store(
                session, LLMFinder(on_settings, recorded()), session.get(Sermon, a), shown=8
            )
    finally:
        engine.dispose()
    on = TestClient(create_app(on_settings), base_url="http://127.0.0.1")
    assert "Learning from your decisions: on" in on.get("/sermons").text
    assert "Learned from 3 of your past decisions on other sermons" in on.get(f"/sermons/{a}").text


def test_decisions_are_only_said_to_stay_home_when_that_is_true(
    settings: Settings,
    two_sermons,
    tmp_path: Path,  # type: ignore[no-untyped-def]
) -> None:
    from fastapi.testclient import TestClient

    from churchclips.core.settings import settings_from_dict
    from churchclips.web.app import create_app

    kept = "Your decisions are kept on this computer."
    sent = (
        "If Claude finds your clips, up to 3 clips you approved and 2 you rejected, "
        "with your reasons, are sent to Anthropic as examples."
    )

    def pages(provider: str, learning: bool) -> str:
        built = settings_from_dict(
            {
                "paths": {"data_dir": "data"},
                "llm": {"provider": provider},
                "finder": {
                    "learn_from_decisions": learning,
                    "examples_approved": 3,
                    "examples_rejected": 2,
                },
            },
            base_dir=tmp_path,
        )
        c = TestClient(create_app(built), base_url="http://127.0.0.1")
        return c.get("/sermons").text + c.get("/settings").text

    both = pages("anthropic", True)
    assert both.count(kept) == 2 and both.count(sent) == 2
    for provider, learning in (("anthropic", False), ("openai_compatible", True)):
        page = pages(provider, learning)
        assert kept in page and "are sent to Anthropic" not in page
    assert "stay on this computer" not in both
