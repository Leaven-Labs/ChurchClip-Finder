"""Two actions on one clip at the same moment, each in its own thread and session, as the
web server runs them. Whatever the timing, a clip without its whole answer is never approved."""

from __future__ import annotations

import html
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from churchclips.core.database import make_engine, make_session_factory
from churchclips.core.models import CandidateRow
from churchclips.core.settings import Settings
from churchclips.review import service
from churchclips.web.routes import actions, vertical
from churchclips.web.routes.common import sentences_of_run
from tests.finder_fixture import synthetic_sentences
from tests.test_web import candidate, candidate_id, client, seed

Action = Callable[[Session, int, Settings], Any]


def approve(session: Session, cid: int, settings: Settings) -> None:
    service.decide(session, cid, "approve", sentences=synthetic_sentences(), clips=settings.clips)


def nudge_back(session: Session, cid: int, settings: Settings) -> None:
    service.nudge(session, cid, "end", -1, synthetic_sentences(), settings.clips)


def reset(session: Session, cid: int, settings: Settings) -> None:
    service.reset(session, cid, synthetic_sentences(), settings.clips)


def answered_clip(settings: Settings, tmp_path: Path) -> int:
    """A clip nudged to take in its whole answer (18-24). Found as 18-23, without it."""
    seed(settings, tmp_path)
    cid = candidate_id(settings, 18, 23)
    client(settings).post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": 1})
    assert candidate(settings, cid).failed_check is None
    return cid


def overlap(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    cid: int,
    first: Action,
    pause_in: str,
    second: Action,
) -> list[BaseException]:
    """Both sessions load the clip, as the routes do. ``first`` then runs until it calls
    ``pause_in`` and waits there, with the clip already read; ``second`` starts; and the first
    goes on once the second has finished, or has had 0.2 s and is still waiting."""
    paused, go_on = threading.Event(), threading.Event()
    real = getattr(service, pause_in)

    def pausing(*args: Any, **kwargs: Any) -> Any:
        if threading.current_thread().name == "first":
            paused.set()
            assert go_on.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(service, pause_in, pausing)
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    both_loaded = threading.Barrier(2, timeout=5)
    errors: list[BaseException] = []

    def run(action: Action, wait_for: threading.Event | None) -> None:
        try:
            with sessions() as session:
                loaded = session.get(CandidateRow, cid)  # kept, so the session stays stale
                both_loaded.wait()
                if wait_for is not None:
                    assert wait_for.wait(5)
                action(session, cid, settings)
                assert loaded is not None
        except BaseException as exc:
            errors.append(exc)

    one = threading.Thread(target=run, args=(first, None), name="first", daemon=True)
    two = threading.Thread(target=run, args=(second, paused), name="second", daemon=True)
    try:
        one.start()
        two.start()
        assert paused.wait(5)
        two.join(0.2)
        go_on.set()
        one.join(10)
        two.join(10)
        assert not one.is_alive() and not two.is_alive()
    finally:
        go_on.set()
        engine.dispose()
    return errors


@pytest.mark.parametrize("edit", [nudge_back, reset])
def test_an_edit_during_an_approval_takes_the_approval_back(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edit: Action
) -> None:
    cid = answered_clip(settings, tmp_path)
    errors = overlap(settings, monkeypatch, cid, approve, "problems_now", edit)
    row = candidate(settings, cid)
    assert service.current_range(row) == (18, 23)  # the edit was kept
    assert row.status == "proposed"
    assert errors == []


@pytest.mark.parametrize("edit", [nudge_back, reset])
def test_an_approval_during_an_edit_is_refused(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edit: Action
) -> None:
    cid = answered_clip(settings, tmp_path)
    errors = overlap(settings, monkeypatch, cid, edit, "_edited", approve)
    row = candidate(settings, cid)
    assert service.current_range(row) == (18, 23)
    assert row.status == "proposed"
    assert len(errors) == 1 and isinstance(errors[0], service.ReviewError)
    assert [p.code for p in errors[0].problems] == ["unanswered_setup"]


def test_a_failed_action_leaves_nothing_behind(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error inside an action undoes it and lets the next one in."""
    cid = answered_clip(settings, tmp_path)

    def broken(*_: object) -> None:
        raise RuntimeError("broken")

    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            with monkeypatch.context() as m:
                m.setattr(service, "recheck", broken)
                with pytest.raises(RuntimeError, match="broken"):
                    nudge_back(session, cid, settings)
            approve(session, cid, settings)
    finally:
        engine.dispose()
    row = candidate(settings, cid)
    assert (service.current_range(row), row.status) == ((18, 24), "approved")


def change_after_loading(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, cid: int, change: Action
) -> None:
    """Run ``change`` in another session once the route has loaded the clip."""

    def then_change(session: Session, run: Any) -> Any:
        engine = make_engine(settings)
        try:
            with make_session_factory(engine)() as other:
                change(other, cid, settings)
        finally:
            engine.dispose()
        return sentences_of_run(session, run)

    monkeypatch.setattr(actions, "sentences_of_run", then_change)


def test_the_approve_route_checks_and_shows_the_stored_clip(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = answered_clip(settings, tmp_path)
    change_after_loading(settings, monkeypatch, cid, nudge_back)
    card = client(settings).post(f"/candidates/{cid}/decide", data={"action": "approve"}).text
    assert "Can't approve: Raises something without" in html.unescape(card)
    assert "sentences 18\u201323" in card
    assert candidate(settings, cid).status == "proposed"


def test_the_reset_route_shows_the_stored_clip_when_there_is_nothing_to_reset(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = answered_clip(settings, tmp_path)
    change_after_loading(settings, monkeypatch, cid, reset)
    card = client(settings).post(f"/candidates/{cid}/reset").text
    assert "sentences 18\u201323" in card and "nudged" not in card


def test_saving_the_framing_shows_the_stored_clip(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Following the speaker takes seconds, long enough for the clip to change meanwhile."""
    cid = answered_clip(settings, tmp_path)
    c = client(settings)
    c.post(f"/candidates/{cid}/decide", data={"action": "approve"})

    def slow_track(*_: object) -> None:
        engine = make_engine(settings)
        try:
            with make_session_factory(engine)() as other:
                nudge_back(other, cid, settings)
        finally:
            engine.dispose()

    monkeypatch.setattr(vertical, "track_for", slow_track)
    monkeypatch.setattr(vertical, "find_ffmpeg", lambda _: Path("ffmpeg"))
    card = c.post(f"/candidates/{cid}/vertical", data={"crop_x": "0.3", "follow": "true"}).text
    assert "sentences 18\u201323" in card and "Vertical clip (9:16)" not in card
    row = candidate(settings, cid)
    assert (row.status, row.framing["x"]) == ("proposed", 0.3)  # type: ignore[index]
