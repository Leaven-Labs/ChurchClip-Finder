from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from churchclips.cli import app
from churchclips.core.database import make_engine, make_session_factory, upgrade_database
from churchclips.core.models import (
    CandidateRow,
    EvalRun,
    Run,
    Sermon,
    SermonMapRow,
    Transcript,
)
from churchclips.core.models import Sentence as SentenceRow
from churchclips.core.settings import Settings
from churchclips.finder.llm_finder import LLMFinder
from churchclips.finder.service import run_and_store
from churchclips.llm import LLMError
from tests.finder_fixture import recorded, synthetic_sentences

HASH = "abcdefabcdef" + "0" * 52
runner = CliRunner()


def seed(settings: Settings) -> None:
    upgrade_database(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            sermon = Sermon(
                title="Synthetic",
                source_path="/v.mp4",
                file_hash=HASH,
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
                        for s in synthetic_sentences()
                    ],
                )
            )
            session.add(sermon)
    finally:
        engine.dispose()


def rows(settings: Settings, model: type) -> list:  # type: ignore[type-arg]
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            return list(session.scalars(select(model)))
    finally:
        engine.dispose()


@pytest.fixture
def use_recorded(monkeypatch: pytest.MonkeyPatch) -> list:  # type: ignore[type-arg]
    """Make the CLI's provider the recorded one."""
    made: list = []

    def fake_get_provider(settings, provider=None, model=None):  # type: ignore[no-untyped-def]
        p = recorded()
        made.append(p)
        return p

    monkeypatch.setattr("churchclips.llm.get_provider", fake_get_provider)
    return made


def test_run_is_stored_with_map_and_every_candidate(settings: Settings) -> None:
    seed(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            sermon = session.scalars(select(Sermon)).one()
            stored = run_and_store(session, LLMFinder(settings, recorded()), sermon, shown=8)
    finally:
        engine.dispose()
    assert stored.error is None
    (run,) = rows(settings, Run)
    assert (run.status, run.provider, run.calls) == ("succeeded", "recorded", 16)
    assert run.prompt_versions["candidates"] == "v1"
    assert set(run.timings or {}) == {"map", "candidates", "checks", "choose"}
    assert run.timings == {
        k: round(v, 2) for k, v in (stored.finder_run.timings if stored.finder_run else {}).items()
    }
    candidates = rows(settings, CandidateRow)
    assert len(candidates) == 11
    shown = sorted((c for c in candidates if c.rank), key=lambda c: c.rank)
    assert [(c.start_index, c.end_index) for c in shown] == [(4, 9), (27, 32), (56, 59), (10, 15)]
    assert all(c.status == "proposed" for c in candidates)
    setup = next(c for c in candidates if c.start_index == 18)
    assert "without its whole answer" in (setup.failed_check or "")
    lighthouse = shown[0]
    assert lighthouse.scores == {"standalone": 5, "hook": 4, "payoff": 5, "total": 14.0}
    assert lighthouse.text.startswith("Have you ever met")


def test_failed_run_keeps_only_its_row(settings: Settings) -> None:
    seed(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            sermon = session.scalars(select(Sermon)).one()
            finder = LLMFinder(settings, recorded(map=["{", "{"]))
            stored = run_and_store(session, finder, sermon, shown=8)
    finally:
        engine.dispose()
    assert stored.finder_run is None and "unusable twice" in (stored.error or "")
    from churchclips.finder.service import raw_answers_path

    raw = json.loads(
        raw_answers_path(settings.paths.data_dir, stored.run_id).read_text(encoding="utf-8")
    )
    assert [r["text"] for r in raw] == ["{", "{"]
    (run,) = rows(settings, Run)
    assert run.status == "failed"
    assert run.calls == 2
    assert not run.timings  # the map never finished, so no step has a time
    assert rows(settings, CandidateRow) == []
    assert rows(settings, SermonMapRow) == []


def test_cli_find(settings: Settings, use_recorded: list) -> None:  # type: ignore[type-arg]
    seed(settings)
    result = runner.invoke(app, ["find", HASH[:12]])
    assert result.exit_code == 0, result.output
    out = result.output
    assert "Run 1: Synthetic (recorded recorded-model)" in out
    assert "Big idea: Grace meets people before they are ready." in out
    assert "1. 00:00:22.8 - 00:00:55.8 (33.0 s)  story  The lighthouse keeper" in out
    assert "Flag: opens with a connective ('but')" in out
    assert "11 proposed, 4 failed checks, 3 left out, 4 shown." in out
    assert "cost unknown" in out


def test_cli_find_reports_failure(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(settings)
    monkeypatch.setattr(
        "churchclips.llm.get_provider", lambda *a, **k: recorded(map=["nope", "nope"])
    )
    result = runner.invoke(app, ["find", HASH[:12]])
    assert result.exit_code == 1
    assert "Run 1 failed" in result.output


def test_cli_find_unknown_sermon(use_recorded: list) -> None:  # type: ignore[type-arg]
    result = runner.invoke(app, ["find", "c" * 12])
    assert result.exit_code == 1
    assert "churchclips transcribe" in result.output


def test_cli_eval_llm(settings: Settings, use_recorded: list, tmp_path: Path) -> None:  # type: ignore[type-arg]
    seed(settings)
    golden = tmp_path / "golden"
    golden.mkdir()
    (golden / "s.yaml").write_text(
        f'sermon: "s"\nvideo_sha256: {HASH[:12]}\nclips:\n'
        '  - {start: "0:23", end: "0:55"}\n  - {start: "4:00", end: "4:30"}\n',
        encoding="utf-8",
    )
    result = runner.invoke(app, ["eval", str(golden), "--finder", "llm"])
    assert result.exit_code == 0, result.output
    assert "llm (candidates v1): found@8" in result.output
    assert "1 of 2" in result.output
    assert "LLM usage: 16 calls" in result.output
    (eval_run,) = rows(settings, EvalRun)
    assert eval_run.finder == "llm"
    assert eval_run.settings["finder"]["prompt_versions"]["map"] == "v1"
    assert eval_run.settings["usage"]["calls"] == 16
    assert eval_run.results["_finder_runs"] == [1]
    assert len(rows(settings, Run)) == 1
    report = Path(eval_run.report_path or "").read_text(encoding="utf-8")
    assert "Finder: recorded recorded-model; prompts system v1, map v1" in report
    assert "16 calls" in report


def test_cli_llm_check(monkeypatch: pytest.MonkeyPatch) -> None:
    class Fails:
        name, model = "anthropic", "m"

        def check(self) -> str:
            raise LLMError("No Claude credentials found. Sign in with `ant auth login`.")

    monkeypatch.setattr("churchclips.llm.get_provider", lambda *a, **k: Fails())
    result = runner.invoke(app, ["llm", "check"])
    assert result.exit_code == 1
    assert "ant auth login" in result.output
    monkeypatch.setattr("churchclips.llm.get_provider", lambda *a, **k: recorded())
    assert runner.invoke(app, ["llm", "check"]).output.strip() == "recorded answers"


def test_failed_run_stores_the_steps_it_finished(settings: Settings) -> None:
    seed(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            sermon = session.scalars(select(Sermon)).one()
            finder = LLMFinder(settings, recorded(candidates=["{", "{"]))
            stored = run_and_store(session, finder, sermon, shown=8)
    finally:
        engine.dispose()
    assert stored.error
    (run,) = rows(settings, Run)
    assert set(run.timings or {}) == {"map"}
    assert rows(settings, CandidateRow) == []
