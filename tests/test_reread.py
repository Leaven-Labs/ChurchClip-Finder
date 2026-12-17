"""Get a cold read of a clip a person made or nudged: the requests, what is kept, and the
section on the card, through the real routes with a recorded provider."""

from __future__ import annotations

import dataclasses
import html
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from churchclips.core.models import CandidateRow, Run
from churchclips.core.settings import Settings, settings_from_dict
from churchclips.finder.llm_finder import LLMFinder
from churchclips.finder.prompts import load_prompt
from churchclips.llm import Completion, LLMError, LLMRequest
from churchclips.llm.recorded import Recorded
from churchclips.review.reread import reread_of
from churchclips.review.service import ClipGone, editing
from churchclips.review.story import story
from churchclips.web.jobs import Job
from tests.finder_fixture import FIXTURES, recorded, synthetic_sentences
from tests.test_clip_maker import database, make, own_clips
from tests.test_web import candidate, client, seed

TEXT = " ".join(s.text for s in synthetic_sentences()[27:33])
HEARD = "The speaker says something true, twice."


def read_answers(**over: str) -> dict[str, list[str]]:
    cold = {
        "gist": HEARD,
        "standalone": 4,
        "hook": 3,
        "payoff": 5,
        "misread_risk": "low",
        "reason": "Clear enough.",
    }
    cold.update({k: v for k, v in over.items() if k in cold})
    fits = {"consistent": True, "reason": "It matches the point."}
    fits.update({k: v for k, v in over.items() if k in fits})
    return {"coldread": [json.dumps(cold)], "consistency": [json.dumps(fits)]}


class Reader(Recorded):
    """A recorded provider that notes whether it was closed, and can wait for a test."""

    def __init__(self, given: dict[str, list[str]] | None = None) -> None:
        super().__init__(given or read_answers())
        self.closed = 0
        self.gate: threading.Event | None = None
        """When set, the consistency call waits for it: the clip can change meanwhile."""
        self.waiting = threading.Event()

    def complete(self, request: LLMRequest) -> Completion:
        if request.purpose == "consistency" and self.gate is not None:
            self.waiting.set()
            assert self.gate.wait(10)
        return super().complete(request)

    def close(self) -> None:
        self.closed += 1


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Reader:
    reader = Reader()
    monkeypatch.setattr("churchclips.llm.get_provider", lambda *a, **k: reader)
    return reader


@pytest.fixture
def app(settings: Settings, tmp_path: Path) -> tuple[TestClient, int, int]:
    sermon_id, run_id = seed(settings, tmp_path)
    return client(settings), sermon_id, run_id


def wait(c: TestClient, cid: int) -> str:
    """The section once the job has finished."""
    for _ in range(200):
        page = html.unescape(c.get(f"/candidates/{cid}/cold-read").text)
        if "Working…" not in page:
            return page
        time.sleep(0.05)
    raise AssertionError("the cold read did not finish")


def own(c: TestClient, settings: Settings, sermon_id: int, run_id: int) -> int:
    make(c, sermon_id, run_id, 27, 32)
    return own_clips(settings)[-1].id


def stored(settings: Settings, cid: int) -> CandidateRow:
    return candidate(settings, cid)


def finder_clip(settings: Settings) -> int:
    with database(settings) as session:
        query = select(CandidateRow.id).where(
            CandidateRow.made_by == "finder", CandidateRow.rank == 1
        )
        return session.scalars(query).first() or 0


def nudge(c: TestClient, cid: int, edge: str = "end", delta: int = 1) -> str:
    return c.post(f"/candidates/{cid}/nudge", data={"edge": edge, "delta": delta}).text


# --- the finder's own requests ----------------------------------------------------------


def test_the_finder_asks_what_it_asked_before(settings: Settings) -> None:
    provider = recorded()
    LLMFinder(settings, provider).run(synthetic_sentences(), shown=8)
    before = json.loads((FIXTURES / "finder_requests.json").read_text(encoding="utf-8"))
    assert [dataclasses.asdict(r) for r in provider.asked] == before


# --- what the model is asked ------------------------------------------------------------


def test_the_cold_read_sees_the_clips_own_words_and_nothing_else(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    mine = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{mine}/cold-read")
    wait(c, mine)
    nudged = finder_clip(settings)
    nudge(c, nudged, "start", 1)
    start = stored(settings, nudged).edited_start_index
    end = stored(settings, nudged).end_index
    now = " ".join(s.text for s in synthetic_sentences()[start : end + 1])
    c.post(f"/candidates/{nudged}/cold-read")
    wait(c, nudged)
    reads = [r for r in provider.asked if r.purpose == "coldread"]
    assert [r.blocks for r in reads] == [
        [f"<clip>\n{TEXT}\n</clip>"],
        [f"<clip>\n{now}\n</clip>"],
    ]
    prompt = load_prompt("coldread", settings.finder.prompt_versions["coldread"])
    assert all(r.system == prompt and r.light for r in reads)
    fits = [r for r in provider.asked if r.purpose == "consistency"]
    assert all(HEARD in r.blocks[0] for r in fits)
    assert all(r.system == load_prompt("consistency", "v1") for r in fits)


# --- what is kept -----------------------------------------------------------------------


def test_the_result_is_kept_with_its_range_and_changes_nothing_else(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, _, _ = app
    provider.answers = {
        k: list(v)
        for k, v in read_answers(misread_risk="high", reason="Heard as his view.").items()
    }
    cid = finder_clip(settings)
    nudge(c, cid)
    before = stored(settings, cid)
    with database(settings) as session:
        run = session.get(Run, before.run_id)
        lines = story(session, run, settings.paths.data_dir)
    provider.gate = threading.Event()
    page = c.post(f"/candidates/{cid}/cold-read").text
    assert "Reading the clip as a first-time listener…" in page and "<article" not in page
    assert provider.waiting.wait(10)
    provider.gate.set()
    done = wait(c, cid)
    after = stored(settings, cid)
    assert after.reread is not None
    assert after.reread["range"] == [after.edited_start_index, after.edited_end_index]
    assert after.reread["provider"] == "recorded" and after.reread["model"] == "recorded-model"
    assert after.reread["misread_risk"] == "high"
    for name in ("status", "scores", "gist", "misread_risk", "misread_reason", "consistent"):
        assert getattr(after, name) == getattr(before, name), name
    assert (after.left_out, after.rank) == (before.left_out, before.rank)
    with database(settings) as session:
        assert story(session, session.get(Run, after.run_id), settings.paths.data_dir) == lines
    assert "Cold read: stands alone 4/5 · hook 3/5 · payoff 5/5" in done
    assert f"A first-time listener hears: {HEARD}" in done
    assert "Could be taken the wrong way: Heard as his view." in done
    assert "<article" not in done and provider.closed == 1


def test_a_listener_who_hears_something_else_is_told(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    provider.answers = {
        "coldread": read_answers()["coldread"],
        "consistency": [json.dumps({"consistent": False, "reason": "It says the opposite."})],
    }
    cid = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{cid}/cold-read")
    page = wait(c, cid)
    assert "May not match what the sermon says: It says the opposite." in page
    assert "Could be taken the wrong way" not in page


def test_the_models_words_are_shown_as_text(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    evil = "<script>alert(1)</script>"
    provider.answers = {
        "coldread": [
            json.dumps(
                {
                    "gist": evil,
                    "standalone": 2,
                    "hook": 2,
                    "payoff": 2,
                    "misread_risk": "high",
                    "reason": evil,
                }
            )
        ],
        "consistency": [json.dumps({"consistent": False, "reason": evil})],
    }
    cid = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{cid}/cold-read")
    wait(c, cid)
    raw = c.get(f"/candidates/{cid}/cold-read").text
    assert "<script>" not in raw and raw.count("&lt;script&gt;") == 3
    assert "<script>" not in c.get(f"/sermons/{sermon_id}").text


# --- a nudge, and Reset -----------------------------------------------------------------


def test_a_nudge_hides_the_result_and_reset_brings_it_back(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{cid}/cold-read")
    wait(c, cid)
    assert HEARD in c.get(f"/sermons/{sermon_id}").text
    assert HEARD not in nudge(c, cid)
    assert reread_of(stored(settings, cid)) is None
    assert stored(settings, cid).reread is not None  # kept, not shown
    assert HEARD in c.post(f"/candidates/{cid}/reset").text


def test_the_finders_read_is_labelled_on_a_nudged_clip(
    settings: Settings, app: tuple[TestClient, int, int]
) -> None:
    c, sermon_id, _ = app
    cid = finder_clip(settings)
    plain = c.get(f"/sermons/{sermon_id}").text
    assert (
        "Cold read: stands alone" in plain
        and "reread-" not in plain.split(f'id="cand-{cid}"')[1].split("</article>")[0]
    )
    card = nudge(c, cid)
    assert "Cold read of the clip as it was found: stands alone" in card
    assert "Cold read: stands alone" not in card.replace(
        "Cold read of the clip as it was found: stands alone", ""
    )
    assert "what a first-time listener hears" not in card
    assert "what a first-time listener hears" in c.post(f"/candidates/{cid}/reset").text


def test_a_clip_nudged_while_the_model_answers_keeps_the_read_but_does_not_show_it(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    provider.gate = threading.Event()
    c.post(f"/candidates/{cid}/cold-read")
    assert provider.waiting.wait(10)
    nudge(c, cid)
    provider.gate.set()
    page = wait(c, cid)
    assert "The clip changed while it was being read. Get another cold read." in page
    assert HEARD not in page and "Get a cold read" in page
    assert stored(settings, cid).reread["range"] == [27, 32]  # type: ignore[index]
    assert provider.closed == 1
    # A card drawn before the next poll still tells how it ended.
    assert "The clip changed while it was being read." in c.get(f"/sermons/{sermon_id}").text
    # Reset: the clip is as it was read, so the result shows, and the message goes.
    card = c.post(f"/candidates/{cid}/reset").text
    assert f"A first-time listener hears: {HEARD}" in card
    assert "The clip changed while it was being read." not in card
    assert "Read it again" in card


def test_a_late_read_does_not_replace_one_that_fits_the_clip(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{cid}/cold-read")
    wait(c, cid)  # a read of 27-32 is kept
    nudge(c, cid)
    provider.answers = read_answers(gist="A late gist.")
    provider.gate = threading.Event()
    provider.waiting.clear()
    c.post(f"/candidates/{cid}/cold-read")  # of 27-33
    assert provider.waiting.wait(10)
    c.post(f"/candidates/{cid}/reset")  # back to 27-32, which has its read
    provider.gate.set()
    page = wait(c, cid)
    assert "A late gist." not in page and f"A first-time listener hears: {HEARD}" in page
    assert (
        _job(c, cid).message == "The clip changed while it was being read. Get another cold read."
    )
    assert stored(settings, cid).reread["gist"] == HEARD  # type: ignore[index]
    assert f"A first-time listener hears: {HEARD}" in c.post(f"/candidates/{cid}/reset").text


def test_a_clip_removed_while_the_model_answers_ends_the_job(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    provider.gate = threading.Event()
    c.post(f"/candidates/{cid}/cold-read")
    assert provider.waiting.wait(10)
    assert c.post(f"/candidates/{cid}/remove").status_code == 200
    provider.gate.set()
    job = _job(c, cid)
    for _ in range(200):
        if job.status != "running":
            break
        time.sleep(0.05)
    assert (
        job.status == "failed" and job.message == "That clip was removed while it was being read."
    )
    assert own_clips(settings) == [] and provider.closed == 1


def _job(c: TestClient, cid: int) -> Job:
    job = c.app.state.jobs.find("coldread", str(cid))  # type: ignore[attr-defined]
    assert job is not None
    return job


# --- failing ----------------------------------------------------------------------------


def test_an_unusable_answer_twice_fails_plainly_and_keeps_nothing(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    provider.answers = {"coldread": ["not json", "still not json"], "consistency": ["x"]}
    cid = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{cid}/cold-read")
    page = wait(c, cid)
    assert "The model's coldread answer was unusable twice" in page
    assert "Get a cold read" in page  # the message, with the button under it
    assert page.index("unusable twice") < page.index("Get a cold read")
    assert stored(settings, cid).reread is None and provider.closed == 1
    assert [r.purpose for r in provider.asked] == ["coldread", "coldread"]


def test_no_model_ready_links_to_the_models_page(
    settings: Settings, app: tuple[TestClient, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    c, sermon_id, run_id = app

    def none(*a: object, **k: object) -> None:
        raise LLMError("Sign in first.")

    monkeypatch.setattr("churchclips.llm.get_provider", none)
    cid = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{cid}/cold-read")
    page = wait(c, cid)
    assert "No model is ready to read the clip: Sign in first." in page
    assert 'href="/settings/models"' in page and "Get a cold read" in page


def test_a_model_that_fails_at_the_first_call_links_to_the_models_page(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app

    def down(request: LLMRequest) -> Completion:
        raise LLMError("Claude credentials are missing. Sign in first.")

    provider.complete = down  # type: ignore[method-assign]
    cid = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{cid}/cold-read")
    page = wait(c, cid)
    assert "Claude credentials are missing." in page
    assert 'href="/settings/models"' in page and "Get a cold read" in page
    assert provider.closed == 1 and stored(settings, cid).reread is None


def test_an_answer_that_is_only_unusable_does_not_blame_the_model_setup(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    provider.answers = {"coldread": ["no", "no"], "consistency": ["x"]}
    cid = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{cid}/cold-read")
    assert 'href="/settings/models"' not in wait(c, cid)


# --- one model job at a time ------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "message"),
    [
        ("find", "Wait for the search to finish, then try again."),
        ("add", "Wait for the search to finish, then try again."),
        ("coldread", "Another clip is being read. Try again in a moment."),
    ],
)
def test_it_waits_for_another_model_job(
    settings: Settings,
    app: tuple[TestClient, int, int],
    provider: Reader,
    kind: str,
    message: str,
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    release = threading.Event()
    c.app.state.jobs.start(kind, "other", lambda job: release.wait(10))  # type: ignore[attr-defined]
    try:
        page = html.unescape(c.post(f"/candidates/{cid}/cold-read").text)
    finally:
        release.set()
    assert message in page and "Get a cold read" in page and "<article" not in page
    assert provider.asked == [] and c.app.state.jobs.find("coldread", str(cid)) is None  # type: ignore[attr-defined]


def test_two_requests_together_start_one_job(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    provider.gate = threading.Event()
    first = html.unescape(c.post(f"/candidates/{cid}/cold-read").text)
    assert provider.waiting.wait(10)
    again = html.unescape(c.post(f"/candidates/{cid}/cold-read").text)  # the same clip
    for page in (first, again):
        assert "Reading the clip as a first-time listener…" in page
        assert 'hx-get="/candidates/' in page and 'hx-target="#reread-' in page
        assert "Get a cold read" not in page
    provider.gate.set()
    wait(c, cid)
    assert len([r for r in provider.asked if r.purpose == "coldread"]) == 1


def test_the_jobs_object_starts_one_of_a_kind_at_a_time() -> None:
    from churchclips.web.jobs import Busy, Jobs

    jobs, release = Jobs(), threading.Event()
    started: list[str] = []
    refused: list[str] = []

    def go(key: str) -> None:
        try:
            jobs.start("coldread", key, lambda j: release.wait(10), unless_running=("coldread",))
            started.append(key)
        except Busy:
            refused.append(key)

    threads = [threading.Thread(target=go, args=(str(n),)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    release.set()
    assert len(started) == 1 and len(refused) == 7


# --- who gets the button ----------------------------------------------------------------


def test_an_untouched_finder_clip_has_no_button_and_the_route_refuses(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, _ = app
    cid = finder_clip(settings)
    card = c.get(f"/sermons/{sermon_id}").text.split(f'id="cand-{cid}"')[1].split("</article>")[0]
    assert f"reread-{cid}" not in card and "Get a cold read" not in card
    assert c.post(f"/candidates/{cid}/cold-read").status_code == 409
    section = c.get(f"/candidates/{cid}/cold-read")  # stops any polling: no job, no button
    assert section.status_code == 200 and "Get a cold read" not in section.text
    assert provider.asked == []
    assert c.post("/candidates/999999/cold-read").status_code == 404
    assert c.get("/candidates/999999/cold-read").text.strip() == '<div id="reread-999999"></div>'
    assert f'id="reread-{cid}"' in nudge(c, cid)
    c.post(f"/candidates/{cid}/reset")
    assert f'id="reread-{cid}"' not in c.get(f"/sermons/{sermon_id}").text


def test_the_section_is_on_its_own_outside_any_form(
    settings: Settings, app: tuple[TestClient, int, int]
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    card = c.get(f"/sermons/{sermon_id}").text.split(f'id="cand-{cid}"')[1].split("</article>")[0]
    before, section = card.split(f'<div id="reread-{cid}"')
    assert before.count("<form") == before.count("</form>")
    assert "<form" not in section.split("</div>")[0]


def test_the_claude_line_follows_the_setting_only(
    settings: Settings, tmp_path: Path, app: tuple[TestClient, int, int]
) -> None:
    c, sermon_id, run_id = app
    own(c, settings, sermon_id, run_id)
    line = "Claude reads this clip, the sermon's main idea and the part around it at Anthropic."
    page = html.unescape(c.get(f"/sermons/{sermon_id}").text)
    assert "Get a cold read" in page and line in page
    local = settings_from_dict(
        {"paths": {"data_dir": "data"}, "llm": {"provider": "openai_compatible"}},
        base_dir=tmp_path,
    )
    page = html.unescape(client(local).get(f"/sermons/{sermon_id}").text)
    assert "Get a cold read" in page and "at Anthropic" not in page


def test_the_claude_line_says_what_the_two_requests_send(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{cid}/cold-read")
    wait(c, cid)
    read, fits = provider.asked
    assert read.blocks == [f"<clip>\n{TEXT}\n</clip>"]
    sermon_map = json.loads((FIXTURES / "map.json").read_text(encoding="utf-8"))
    sentences = [s.text for s in synthetic_sentences()]
    point = next(p for p in sermon_map["points"] if p["start"] <= 27 <= p["end"])
    around = " ".join(sentences[point["start"] : point["end"] + 1])
    assert fits.blocks == [
        f"<gist>\n{HEARD}\n</gist>",
        f"<big_idea>\n{sermon_map['big_idea']}\n</big_idea>",
        f"<point>\n{point['label']}: {around}\n</point>",
    ]  # the clip's gist, the main idea, and the part around it: nothing else of the sermon


def test_the_button_offers_another_read_after_a_result(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{cid}/cold-read")
    page = wait(c, cid)
    assert "Read it again" in page and "Get a cold read" not in page
    assert "Get a cold read" in nudge(c, cid)  # the result is hidden, so it is the first read


def test_the_poll_answers_without_drawing_the_whole_card(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    provider.gate = threading.Event()
    c.post(f"/candidates/{cid}/cold-read")

    def never(*a: object, **k: object) -> None:
        raise AssertionError("the whole card was worked out")

    monkeypatch.setattr("churchclips.web.cards.cards_for", never)
    monkeypatch.setattr("churchclips.web.routes.common.sentences_of_run", never, raising=False)
    assert "Working…" in c.get(f"/candidates/{cid}/cold-read").text
    provider.gate.set()
    assert "Read it again" in wait(c, cid)


def test_the_poll_stops_when_the_clip_no_longer_qualifies_or_is_gone(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    cid = finder_clip(settings)
    nudge(c, cid)
    provider.gate = threading.Event()
    c.post(f"/candidates/{cid}/cold-read")
    c.post(f"/candidates/{cid}/reset")  # in another tab
    page = c.get(f"/candidates/{cid}/cold-read")
    assert page.status_code == 200 and f'id="reread-{cid}"' in page.text
    assert "hx-get" not in page.text and "Get a cold read" not in page.text
    provider.gate.set()
    mine = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{mine}/remove")
    gone = c.get(f"/candidates/{mine}/cold-read")
    assert gone.status_code == 200 and gone.text.strip() == f'<div id="reread-{mine}"></div>'
    assert c.post(f"/candidates/{mine}/cold-read").status_code == 404


def test_what_was_left_out_is_about_the_clip_as_it_was_found(
    settings: Settings, app: tuple[TestClient, int, int]
) -> None:
    c, sermon_id, _ = app
    cid = finder_clip(settings)
    with database(settings) as session:
        row = session.get(CandidateRow, cid)
        assert row is not None
        row.left_out = "a close copy of another clip"
        session.commit()
    assert "Left out: a close copy" in c.get(f"/sermons/{sermon_id}").text
    card = nudge(c, cid, "end", -1)
    assert "Left out as it was found: a close copy of another clip" in card
    assert "Left out: a close" not in card


def test_a_clip_without_times_has_no_button_and_the_route_refuses(
    settings: Settings, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    with database(settings) as session:
        row = session.get(CandidateRow, cid)
        assert row is not None
        row.start_time = None
        session.commit()
    assert "Get a cold read" not in c.get(f"/sermons/{sermon_id}").text
    assert c.post(f"/candidates/{cid}/cold-read").status_code == 409
    assert provider.asked == []


def test_a_removed_clip_has_no_job_left_to_poll_and_cannot_be_read(
    settings: Settings, app: tuple[TestClient, int, int]
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    c.post(f"/candidates/{cid}/remove")
    assert c.post(f"/candidates/{cid}/cold-read").status_code == 404
    with database(settings) as session, pytest.raises(ClipGone), editing(session, cid):
        pass


def test_a_button_from_before_the_model_changed_does_not_start_a_read(
    settings: Settings, tmp_path: Path, app: tuple[TestClient, int, int], provider: Reader
) -> None:
    c, sermon_id, run_id = app
    cid = own(c, settings, sermon_id, run_id)
    shown = c.get(f"/sermons/{sermon_id}").text
    assert "Claude reads this clip" in html.unescape(shown)
    c.app.state.settings = c.app.state.settings.model_copy(  # type: ignore[attr-defined]
        update={
            "llm": c.app.state.settings.llm.model_copy(update={"provider": "openai_compatible"})
        }  # type: ignore[attr-defined]
    )
    page = html.unescape(
        c.post(f"/candidates/{cid}/cold-read", data={"provider": "anthropic"}).text
    )
    assert "The model in Settings changed. Press again to use it." in page
    assert "Get a cold read" in page and "at Anthropic" not in page
    assert provider.asked == [] and c.app.state.jobs.find("coldread", str(cid)) is None  # type: ignore[attr-defined]
    again = c.post(f"/candidates/{cid}/cold-read", data={"provider": "openai_compatible"}).text
    assert "Reading the clip" in html.unescape(again)
    wait(c, cid)
