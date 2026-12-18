from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from churchclips.core.database import make_engine, make_session_factory
from churchclips.core.models import CandidateRow, Sermon, Transcript
from churchclips.core.settings import Settings, VerticalSettings
from churchclips.vertical import draw
from churchclips.vertical.captions import (
    CaptionError,
    CaptionWord,
    apply_corrections,
    chunks,
    clip_words,
    states,
)
from churchclips.vertical.framing import OUT_H, OUT_W, Framing, window_for
from churchclips.vertical.render import VerticalClip, build_command, render_vertical
from churchclips.vertical.service import vertical_clip
from churchclips.web.app import create_app
from tests.test_web import candidate, candidate_id, second_run, seed, set_row

FFMPEG = shutil.which("ffmpeg")


def words(*spec: tuple[str, float, float]) -> list[CaptionWord]:
    return [CaptionWord(t, a, b) for t, a, b in spec]


def steady(text: str, step: float = 0.4) -> list[CaptionWord]:
    return [CaptionWord(w, i * step, i * step + 0.3) for i, w in enumerate(text.split())]


# --- framing -----------------------------------------------------------------------------


def crop_at(width: int, height: int, x: float):  # type: ignore[no-untyped-def]
    return window_for(width, height, Framing.from_json({"x": x}))


def test_crop_is_a_full_height_9_by_16_window() -> None:
    c = crop_at(1920, 1080, 0.5)
    assert (c.width, c.height, c.x) == (608, 1080, 656)
    assert c.filter() == "crop=608:1080:656:0"
    assert crop_at(1280, 720, 0.5).width % 2 == 0 and crop_at(1280, 720, 0.5).width in (404, 406)


def test_crop_stays_inside_the_frame() -> None:
    assert crop_at(1920, 1080, 0.0).x == 0
    assert crop_at(1920, 1080, 1.0).x == 1920 - 608
    assert crop_at(1920, 1080, 7.0).x == 1920 - 608  # clamped
    assert crop_at(1921, 1081, 0.3).x % 2 == 0


# --- captions ----------------------------------------------------------------------------


def test_chunks_break_at_sentences_commas_pauses_and_length() -> None:
    w = words(
        ("Amen.", 0.0, 0.3),
        ("Grace", 0.4, 0.7), ("comes", 0.8, 1.0), ("first,", 1.1, 1.4),
        ("then", 1.5, 1.7), ("everything", 1.8, 2.2),
        ("else", 3.0, 3.2), ("follows", 3.3, 3.6), ("it", 3.7, 3.8),
        ("a", 3.9, 4.0), ("b", 4.1, 4.2),
    )  # fmt: skip
    groups = [[x.text for x in g] for g in chunks(w)]
    assert groups == [
        ["Amen."],  # sentence end
        ["Grace", "comes", "first,"],  # comma
        ["then", "everything"],  # pause before "else"
        ["else", "follows", "it", "a"],  # four words
        ["b"],
    ]


def test_long_words_split_by_characters() -> None:
    groups = chunks(steady("unconditionally extraordinarily wonderful grace"))
    assert all(len(" ".join(x.text for x in g)) <= 22 or len(g) == 1 for g in groups)


def test_states_highlight_each_word_while_spoken() -> None:
    s = states(steady("Grace comes first."), clip_seconds=5.0)
    assert [(x.words, x.active) for x in s] == [(("Grace", "comes", "first."), i) for i in range(3)]
    assert s[0].start == 0.0 and s[1].start == pytest.approx(0.4)
    assert s[2].end == pytest.approx(0.8 + 0.3 + 0.4)  # lingers briefly after the last word


def test_states_never_run_past_the_clip() -> None:
    assert states(steady("One two three"), clip_seconds=0.9)[-1].end <= 0.9


def test_clip_words_are_the_transcript_words_timed_from_the_cut() -> None:
    raw = [
        {"text": " Before", "start": 9.0, "end": 9.5},
        {"text": " Grace", "start": 10.0, "end": 10.4},
        {"text": " abounds.", "start": 10.5, "end": 11.0},
    ]
    assert clip_words(raw, 1, 2, clip_start=9.75) == words(
        ("Grace", pytest.approx(0.25), pytest.approx(0.65)),
        ("abounds.", pytest.approx(0.75), pytest.approx(1.25)),
    )


def test_corrections_are_one_for_one() -> None:
    w = steady("Grace a bounds")
    fixed = apply_corrections(w, ["Grace", "abounds", "here"])
    assert [x.text for x in fixed] == ["Grace", "abounds", "here"]
    assert [x.start for x in fixed] == [x.start for x in w]  # timings untouched
    with pytest.raises(CaptionError, match="one for one"):
        apply_corrections(w, ["Grace", "abounds"])
    with pytest.raises(CaptionError, match="single word"):
        apply_corrections(w, ["Grace", "two words", "x"])
    assert apply_corrections(w, None) == w


# --- drawing -----------------------------------------------------------------------------


def test_caption_picture_highlights_the_spoken_word() -> None:
    picture = draw.caption(("Grace", "first"), active=1)
    assert picture.size == (OUT_W, OUT_H) and picture.mode == "RGBA"
    assert picture.getpixel((5, 5))[3] == 0  # transparent away from the text
    band = picture.crop((0, 1100, OUT_W, 1600)).get_flattened_data()
    colors = {px[:3] for px in band if px[3] == 255}
    assert draw.ACCENT[:3] in colors and draw.WHITE[:3] in colors


def test_title_and_end_card_pictures() -> None:
    assert draw.title("A title that is long enough to wrap onto two lines").size == (OUT_W, OUT_H)
    card = draw.end_card("Watch the full message", "Our Church on YouTube")
    assert card.getpixel((5, 5)) == draw.CARD_BG


# --- the ffmpeg command ------------------------------------------------------------------


def command(tmp_path: Path, settings: VerticalSettings) -> str:
    clip = VerticalClip(
        tmp_path / "in.mp4", 10.0, 40.0, Framing(), steady("Grace comes first."), "Title"
    )
    return " ".join(
        build_command(Path("ffmpeg"), clip, (1920, 1080), settings, tmp_path, tmp_path / "o.mp4")
    )


def test_command_with_everything_on(tmp_path: Path) -> None:
    cmd = command(tmp_path, VerticalSettings(end_card_line2="Our channel"))
    assert "-ss 10.000 -t 30.000" in cmd
    assert "crop=608:1080:656:0,scale=1080:1920" in cmd
    assert "tpad=stop_mode=clone:stop_duration=3.000" in cmd
    assert "-f concat" in cmd and "enable='lt(t,3.000)'" in cmd and "enable='gte(t,30.000)'" in cmd
    assert "loudnorm=I=-14" in cmd and "apad=pad_dur=3.000" in cmd
    assert "-t 33.000" in cmd
    track = (tmp_path / "captions.ffconcat").read_text(encoding="utf-8")
    assert track.startswith("ffconcat version 1.0") and "cap0002.png" in track


def test_each_part_can_be_turned_off(tmp_path: Path) -> None:
    cmd = command(
        tmp_path,
        VerticalSettings(captions=False, title=False, end_card=False, normalize_loudness=False),
    )
    assert "-f concat" not in cmd and "title.png" not in cmd
    assert "tpad" not in cmd and "end.png" not in cmd and "loudnorm" not in cmd
    assert "[0:a]anull[a]" in cmd and "-t 30.000" in cmd


@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not on PATH")
def test_real_render_is_1080_by_1920_with_the_end_card(tmp_path: Path) -> None:
    ffmpeg = Path(FFMPEG or "ffmpeg")
    ffprobe = ffmpeg.with_name("ffprobe.exe" if ffmpeg.suffix == ".exe" else "ffprobe")
    source = tmp_path / "src.mp4"
    subprocess.run(
        [
            str(ffmpeg), "-v", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=330", "-t", "8", "-c:v", "libx264",
            "-c:a", "aac", "-shortest", str(source),
        ],
        check=True,
    )  # fmt: skip
    clip = VerticalClip(
        source, 2.0, 6.0, Framing(x=0.3), steady("Grace comes first. Amen."), "Test"
    )
    out = render_vertical(
        ffmpeg, ffprobe, clip, VerticalSettings(end_card_seconds=1.0), tmp_path / "v.mp4"
    )
    probe = json.loads(
        subprocess.run(
            [
                str(ffprobe), "-v", "error",
                "-show_entries", "stream=codec_type,width,height:format=duration",
                "-of", "json", str(out),
            ],
            capture_output=True, text=True, check=True,
        ).stdout
    )  # fmt: skip
    video = next(s for s in probe["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (1080, 1920)
    assert float(probe["format"]["duration"]) == pytest.approx(5.0, abs=0.1)
    assert any(s["codec_type"] == "audio" for s in probe["streams"])


# --- the review page ---------------------------------------------------------------------


def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), base_url="http://127.0.0.1")


def words_for_seeded(settings: Settings) -> None:
    """Give the seeded transcript word timings matching its sentences."""
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            t = session.scalars(select(Transcript)).one()
            out, n = [], 0
            for s in t.sentences:
                parts = s.text.split()
                step = (s.end - s.start) / len(parts)
                first = n
                for i, p in enumerate(parts):
                    out.append(
                        {
                            "text": " " + p,
                            "start": s.start + i * step,
                            "end": s.start + (i + 1) * step - 0.05,
                            "probability": 1.0,
                        }
                    )
                    n += 1
                s.first_word, s.last_word = first, n - 1
            t.words = out
    finally:
        engine.dispose()  # fmt: skip


def test_approved_clip_gets_the_vertical_section(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    words_for_seeded(settings)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    assert "Share-ready clip" not in c.get(f"/sermons/{sermon_id}").text
    card = c.post(f"/candidates/{cid}/decide", data={"action": "approve"}).text
    assert "Share-ready clip" in card
    assert "Have you ever met a lighthouse keeper?" in card  # caption words box
    assert 'value="The lighthouse keeper"' in card  # title, editable


def test_crop_title_and_caption_fixes_are_saved(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    words_for_seeded(settings)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    c.post(f"/candidates/{cid}/vertical", data={"crop_x": "0.42"})
    assert candidate(settings, cid).framing["x"] == pytest.approx(0.42)  # type: ignore[index]
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            last = session.get(Sermon, sermon_id).last_framing  # type: ignore[union-attr]
            assert last["x"] == pytest.approx(0.42)
    finally:
        engine.dispose()

    original = c.post(f"/candidates/{cid}/vertical", data={"title": "A keeper's light"}).text
    assert candidate(settings, cid).title_override == "A keeper's light"
    text = original.split('name="caption"')[1].split(">", 1)[1].split("</textarea>")[0]
    fixed = text.replace("lighthouse", "light-house", 1)
    c.post(f"/candidates/{cid}/vertical", data={"caption": fixed})
    row = candidate(settings, cid)
    assert row.caption_words is not None and "light-house" in row.caption_words
    refused = c.post(f"/candidates/{cid}/vertical", data={"caption": fixed + " extra"}).text
    assert "one for one" in refused
    c.post(f"/candidates/{cid}/vertical", data={"caption": text})
    assert candidate(settings, cid).caption_words is None  # back to the transcript


KEPT = (
    "Your caption fixes are kept for the clip's earlier sentences. Reset or nudge back to use them."
)


def caption_form(card: str) -> dict[str, str]:
    """What the browser sends when the title and captions form is saved untouched."""
    card = html.unescape(card)
    form = card.split('class="vfields"')[1].split("</form>")[0]
    data = dict(re.findall(r'name="(\w+)" value="([^"]*)"', form))
    data["caption"] = form.split("<textarea")[1].split(">", 1)[1].split("</textarea>")[0]
    return data


def approved_card(c: TestClient, cid: int) -> str:
    return c.post(f"/candidates/{cid}/decide", data={"action": "approve"}).text


def nudged_by_one(c: TestClient, cid: int, delta: int) -> None:
    """Move both ends the same way, and approve again. 4-9 and 5-10 have as many words."""
    for edge in ("end", "start") if delta > 0 else ("start", "end"):
        c.post(f"/candidates/{cid}/nudge", data={"edge": edge, "delta": delta})


def rendered_words(settings: Settings, cid: int) -> list[str]:
    """The caption words the vertical clip would be made with."""
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            row = session.get(CandidateRow, cid)
            assert row is not None
            return [w.text for w in vertical_clip(session, row, settings).words]
    finally:
        engine.dispose()


def corrected_clip(settings: Settings, tmp_path: Path) -> tuple[TestClient, int, list[str]]:
    """Clip 4-9, approved, with "lighthouse" corrected. Returns the corrected words too."""
    seed(settings, tmp_path)
    words_for_seeded(settings)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    form = caption_form(approved_card(c, cid))
    form["caption"] = form["caption"].replace("lighthouse", "light-house")
    card = c.post(f"/candidates/{cid}/vertical", data=form).text
    assert "(corrected)" in card and KEPT not in html.unescape(card)
    assert candidate(settings, cid).caption_range == [4, 9]
    return c, cid, form["caption"].split()


def test_caption_fixes_never_land_on_other_sentences(settings: Settings, tmp_path: Path) -> None:
    c, cid, fixed = corrected_clip(settings, tmp_path)
    assert rendered_words(settings, cid) == fixed
    nudged_by_one(c, cid, 1)
    card = approved_card(c, cid)
    words_now = caption_form(card)["caption"].split()
    assert len(words_now) == len(fixed)  # only the sentences tell them apart
    assert words_now[0] == "Sentence" and "light-house" not in words_now
    assert rendered_words(settings, cid) == words_now
    assert KEPT in html.unescape(card) and "(corrected)" not in card
    assert candidate(settings, cid).caption_words == fixed  # kept, not deleted


@pytest.mark.parametrize("way_back", ["nudge", "reset"])
def test_caption_fixes_come_back_with_their_sentences(
    settings: Settings, tmp_path: Path, way_back: str
) -> None:
    c, cid, fixed = corrected_clip(settings, tmp_path)
    nudged_by_one(c, cid, 1)
    if way_back == "nudge":
        nudged_by_one(c, cid, -1)
    else:
        c.post(f"/candidates/{cid}/reset")
    card = approved_card(c, cid)
    assert caption_form(card)["caption"].split() == fixed == rendered_words(settings, cid)
    assert "(corrected)" in card and KEPT not in html.unescape(card)


def test_another_word_count_no_longer_stops_the_vertical_clips(
    settings: Settings, tmp_path: Path
) -> None:
    c, cid, fixed = corrected_clip(settings, tmp_path)
    c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": -1})
    assert KEPT in html.unescape(approved_card(c, cid))
    assert len(rendered_words(settings, cid)) < len(fixed)
    # Fixes from an older version that no longer fit are set aside too.
    set_row(settings, cid, caption_range=[4, 8])
    assert "light-house" not in rendered_words(settings, cid)


def test_saving_a_title_or_framing_keeps_set_aside_fixes(
    settings: Settings, tmp_path: Path
) -> None:
    c, cid, fixed = corrected_clip(settings, tmp_path)
    nudged_by_one(c, cid, 1)
    form = caption_form(approved_card(c, cid))
    form["title"] = "A new title"
    card = c.post(f"/candidates/{cid}/vertical", data=form).text
    assert KEPT in html.unescape(card)
    c.post(f"/candidates/{cid}/vertical", data={"crop_x": "0.4"})
    row = candidate(settings, cid)
    assert (row.title_override, row.framing["x"]) == ("A new title", 0.4)  # type: ignore[index]
    assert (row.caption_words, row.caption_range) == (fixed, [4, 9])


def test_new_fixes_replace_the_set_aside_ones(settings: Settings, tmp_path: Path) -> None:
    c, cid, _ = corrected_clip(settings, tmp_path)
    nudged_by_one(c, cid, 1)
    form = caption_form(approved_card(c, cid))
    form["caption"] = form["caption"].replace("anyway.", "any-way.")
    card = c.post(f"/candidates/{cid}/vertical", data=form).text
    assert KEPT not in html.unescape(card) and "(corrected)" in card
    row = candidate(settings, cid)
    assert row.caption_range == [5, 10] and row.caption_words == form["caption"].split()


def test_a_form_shown_for_other_sentences_saves_no_captions(
    settings: Settings, tmp_path: Path
) -> None:
    """The page was open while the clip was nudged, in another tab say."""
    seed(settings, tmp_path)
    words_for_seeded(settings)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    form = caption_form(approved_card(c, cid))
    nudged_by_one(c, cid, 1)
    approved_card(c, cid)
    form["caption"] = form["caption"].replace("lighthouse", "light-house")
    form["title"] = "A new title"
    card = html.unescape(c.post(f"/candidates/{cid}/vertical", data=form).text)
    assert "This clip's sentences changed" in card
    row = candidate(settings, cid)
    assert row.caption_words is None and row.title_override == "A new title"
    assert "light-house" not in rendered_words(settings, cid)


def test_only_decisions_refresh_the_export_panel(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    words_for_seeded(settings)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    decision = c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    assert decision.headers["HX-Trigger"] == "decided"
    saved = c.post(f"/candidates/{cid}/vertical", data={"crop_x": "0.3"})
    assert "HX-Trigger" not in saved.headers


def test_vertical_render_job(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    words_for_seeded(settings)
    second_run(settings, (1, 2, 1, "approved"))  # a clip of another run, earlier in the sermon
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    made: list[VerticalClip] = []

    def fake_render(ffmpeg, ffprobe, clip, vertical, dest):  # type: ignore[no-untyped-def]
        made.append(clip)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"mp4")
        return dest

    monkeypatch.setattr("churchclips.web.routes.vertical.render_vertical", fake_render)
    monkeypatch.setattr("churchclips.web.routes.vertical.find_ffmpeg", lambda s: Path("ffmpeg"))
    c.post(f"/sermons/{sermon_id}/vertical")
    import time

    for _ in range(50):
        if len(made) == 2:
            break
        time.sleep(0.05)
    time.sleep(0.1)
    assert len(made) == 2
    clip = made[1]
    assert clip.title == "The lighthouse keeper" and clip.framing == Framing()
    assert clip.words[0].text == "Have" and clip.words[0].start == pytest.approx(0.25)
    out = settings.paths.data_dir / "exports" / f"synthetic-sermon-{sermon_id}" / "vertical"
    # the other run's clip is first in the sermon, so this one is number 2, as in the cut list
    assert (out / "02-the-lighthouse-keeper.mp4").is_file()
    cut_list = json.loads(c.get(f"/sermons/{sermon_id}/clips.json").text)["clips"]
    assert [x["file"] for x in cut_list][1] == "02-the-lighthouse-keeper.mp4"
    card = c.post(f"/candidates/{cid}/vertical", data={"title": "The lighthouse keeper"}).text
    assert "Made:" in card and "02-the-lighthouse-keeper.mp4" in card
    assert "Changed since you made it" not in card
    row = candidate(settings, cid)
    assert row.made_from["file"] == "02-the-lighthouse-keeper.mp4"  # type: ignore[index]

    # A change after it was made: the card still names the file, and says it is out of date.
    card = c.post(f"/candidates/{cid}/vertical", data={"crop_x": "0.2"}).text
    assert "02-the-lighthouse-keeper.mp4" in card and "Changed since you made it" in card
    card = c.post(f"/candidates/{cid}/vertical", data={"title": "Another title"}).text
    assert "Changed since you made it" in card


def test_settings_page_has_the_vertical_switches(settings: Settings) -> None:
    c = client(settings)
    page = c.get("/settings").text
    assert 'name="v_captions" value="true" checked' in page
    c.post(
        "/settings",
        data={
            "min_seconds": "20", "target_seconds": "40", "max_seconds": "60",
            "v_title": "true", "v_end_card_line2": "Our channel",
        },
    )  # fmt: skip
    vertical = c.app.state.settings.vertical  # type: ignore[attr-defined]
    assert (vertical.captions, vertical.title, vertical.end_card) == (False, True, False)
    assert vertical.end_card_line2 == "Our channel"


# --- a clip changed while the vertical job runs -------------------------------------------


def three_approved(settings: Settings, tmp_path: Path) -> tuple[TestClient, list[int]]:
    """Three approved clips in sermon order: a finder's and two a person made."""
    from churchclips.review import service
    from churchclips.review.own_clips import finished_run, make_clip
    from churchclips.web.routes.common import sentences_of_run

    sermon_id, _ = seed(settings, tmp_path)
    words_for_seeded(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            run = finished_run(session, sermon_id)
            sentences = sentences_of_run(session, run)
            ids = [next(c.id for c in run.candidates if (c.start_index, c.end_index) == (4, 9))]
            for first, last in ((27, 32), (40, 45)):
                ids.append(
                    make_clip(session, run, first, last, "", sentences, settings.clips)[0].id
                )
            for cid in ids:
                service.decide(session, cid, "approve", sentences=sentences, clips=settings.clips)
    finally:
        engine.dispose()
    return client(settings), ids


def run_job(web: TestClient, ids: list[int], monkeypatch: pytest.MonkeyPatch, **hooks):  # type: ignore[no-untyped-def]
    """Run the vertical job to the end. ``hooks`` are called with the clip, once per render."""
    import time
    from types import SimpleNamespace

    from churchclips.web.routes import vertical

    made: list[VerticalClip] = []

    def fake_render(ffmpeg, ffprobe, clip, vertical_settings, dest):  # type: ignore[no-untyped-def]
        made.append(clip)
        if hooks.get("during") and len(made) == 1:
            hooks["during"]()
        return dest

    monkeypatch.setattr(vertical, "render_vertical", fake_render)
    monkeypatch.setattr(vertical, "find_ffmpeg", lambda s: Path("ffmpeg"))
    job = vertical._render_job(SimpleNamespace(app=web.app), ids, "changing")  # type: ignore[arg-type]
    for _ in range(100):
        if job.status != "running":
            break
        time.sleep(0.05)
    assert job.status == "done", job.message
    return made, job


def other_session(settings: Settings, change) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            change(session)
    finally:
        engine.dispose()


def test_a_clip_removed_during_the_first_render_is_skipped(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from churchclips.review.own_clips import remove_clip

    web, ids = three_approved(settings, tmp_path)
    made, job = run_job(
        web,
        ids,
        monkeypatch,
        during=lambda: other_session(settings, lambda s: remove_clip(s, ids[1])),
    )
    assert len(made) == 2 and len(job.result) == 2
    assert [Path(f).name[:3] for f in job.result] == ["01-", "03-"]  # numbers kept


def test_a_clip_unapproved_during_the_first_render_is_skipped(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from churchclips.review import service
    from churchclips.web.routes.common import sentences_of_run

    web, ids = three_approved(settings, tmp_path)

    def undo(session):  # type: ignore[no-untyped-def]
        c = session.get(CandidateRow, ids[1])
        service.decide(
            session, ids[1], "undo", sentences=sentences_of_run(session, c.run),
            clips=settings.clips,
        )  # fmt: skip

    made, job = run_job(web, ids, monkeypatch, during=lambda: other_session(settings, undo))
    assert len(made) == 2 and len(job.result) == 2


def test_a_clip_removed_while_its_path_is_worked_out_doesnt_stop_the_job(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from churchclips.review.own_clips import remove_clip
    from churchclips.web.routes import vertical

    web, ids = three_approved(settings, tmp_path)
    real = vertical.vertical_clip

    def tracking(session, c, *args):  # type: ignore[no-untyped-def]
        clip = real(session, c, *args)
        if c.id == ids[1]:
            c.track = {"key": [0, 0, 0]}  # a computed path to save
            other_session(settings, lambda s: remove_clip(s, ids[1]))
        return clip

    monkeypatch.setattr(vertical, "vertical_clip", tracking)
    made, job = run_job(web, ids, monkeypatch)
    assert len(made) == 2 and len(job.result) == 2


def test_a_soft_picture_is_pointed_out(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    words_for_seeded(settings)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    card = c.post(f"/candidates/{cid}/decide", data={"action": "approve"}).text
    assert "look soft" not in card  # 1.8 times from a 1080p video: fine
    set_row(settings, cid, framing={"shape": "9:16", "zoom": 2.0, "x": 0.5, "y": 0.5})
    page = c.get(f"/sermons/{sermon_id}").text
    assert "This will look soft: the picture is enlarged 3.6×." in page  # noqa: RUF001
