"""Each clip's shape, framing and look on the review page, with a preview and a draft."""

from __future__ import annotations

import io
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from churchclips.core.database import make_engine, make_session_factory
from churchclips.core.models import LookRow, Sermon
from churchclips.core.settings import Settings
from churchclips.vertical.looks import BUILT_IN
from churchclips.vertical.render import VerticalClip
from churchclips.web.app import create_app
from tests.test_vertical import words_for_seeded
from tests.test_web import candidate, candidate_id, seed, set_row


def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), base_url="http://127.0.0.1")


@pytest.fixture
def still(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Frames come from a made-up 1920x1080 picture, not the video. Returns the times asked."""
    asked: list[float] = []

    def fake(request, sermon, t):  # type: ignore[no-untyped-def]
        asked.append(t)
        picture = Image.new("RGB", (1920, 1080))
        for x in range(0, 1920, 60):
            picture.paste((x % 255, 80, 160), (x, 0, x + 60, 1080))
        return picture

    monkeypatch.setattr("churchclips.web.routes.vertical.source_still", fake)
    return asked


def approved(settings: Settings, tmp_path: Path) -> tuple[int, int, TestClient]:
    sermon_id, _ = seed(settings, tmp_path)
    words_for_seeded(settings)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    return sermon_id, cid, c


def picture_of(response) -> Image.Image:  # type: ignore[no-untyped-def]
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/jpeg"
    return Image.open(io.BytesIO(response.content))


def test_the_preview_is_the_finished_clip(
    settings: Settings, tmp_path: Path, still: list[float]
) -> None:
    _, cid, c = approved(settings, tmp_path)
    url = f"/candidates/{cid}/preview.jpg"
    assert picture_of(c.get(url)).size == (1080, 1920)
    four = c.get(url, params={"shape": "4:5", "zoom": 1.2, "x": 0.4, "y": 0.5})
    assert picture_of(four).size == (1080, 1350)
    wide = c.get(url, params={"shape": "16:9"})
    assert picture_of(wide).size == (1920, 1080)
    looks = {c.get(url, params={"base": b}).content for b in ("classic", "boxed", "warm")}
    assert len(looks) == 3
    assert c.get(url, params={"size": 140}).content != c.get(url).content
    row = candidate(settings, cid)
    assert row.framing is None and row.look is None  # nothing saved


@pytest.mark.parametrize(
    "params",
    [{"zoom": 5}, {"shape": "7:3"}, {"x": 2}, {"size": 999}, {"base": "sparkly"}, {"text": "red"}],
)
def test_values_out_of_range_are_refused(
    settings: Settings, tmp_path: Path, still: list[float], params: dict[str, object]
) -> None:
    _, cid, c = approved(settings, tmp_path)
    assert c.get(f"/candidates/{cid}/preview.jpg", params=params).status_code == 422
    assert c.post(f"/candidates/{cid}/look", data=params).status_code in (200, 422)


def test_saving_framing(settings: Settings, tmp_path: Path, still: list[float]) -> None:
    sermon_id, cid, c = approved(settings, tmp_path)
    answer = c.post(
        f"/candidates/{cid}/framing", data={"shape": "1:1", "zoom": 1.5, "x": 0.3, "y": 0.4}
    )
    assert answer.status_code == 200 and "<article" not in answer.text
    assert f'id="vnotes-{cid}"' in answer.text
    row = candidate(settings, cid)
    assert row.framing == {"shape": "1:1", "zoom": 1.5, "x": 0.3, "y": 0.4}
    assert row.status == "approved"  # framing isn't a decision
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            assert session.get(Sermon, sermon_id).last_framing == row.framing  # type: ignore[union-attr]
    finally:
        engine.dispose()
    assert c.post(f"/candidates/{cid}/framing", data={"zoom": 9}).status_code == 422
    assert c.post(f"/candidates/{cid}/framing", data={"shape": "2:1"}).status_code == 422


def test_saving_a_look_keeps_only_the_tweaks(
    settings: Settings, tmp_path: Path, still: list[float]
) -> None:
    _, cid, c = approved(settings, tmp_path)
    # A different base look starts fresh: the other controls still show the old look.
    notes = c.post(f"/candidates/{cid}/look", data={"base": "boxed", "size": 130}).text
    assert candidate(settings, cid).look == {"base": "boxed", "tweaks": {}}
    assert 'id="vlook-' in notes and 'hx-swap-oob="true"' in notes  # redrawn with its values
    c.post(f"/candidates/{cid}/look", data={"base": "boxed", "size": 120, "behind": "box"})
    assert candidate(settings, cid).look == {"base": "boxed", "tweaks": {"size": 120}}
    c.post(f"/candidates/{cid}/look", data={"base": "classic"})
    notes = c.post(
        f"/candidates/{cid}/look", data={"base": "classic", "text": "#ffffff", "edge": "#fefefe"}
    ).text
    assert "<article" not in notes and "hx-swap-oob" not in notes
    assert "The text may be hard to read against what is behind it." in notes
    assert candidate(settings, cid).look == {"base": "classic", "tweaks": {"edge": "#fefefe"}}
    c.post(f"/candidates/{cid}/look", data={"base": ""})  # the church's default, no tweaks
    assert candidate(settings, cid).look is None


def test_a_change_after_making_says_so(
    settings: Settings, tmp_path: Path, still: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, cid, c = approved(settings, tmp_path)
    fake_render(monkeypatch, [])
    c.post(f"/candidates/{cid}/vertical/render")
    wait_for(lambda: candidate(settings, cid).made_from is not None)
    notes = c.post(f"/candidates/{cid}/framing", data={"shape": "9:16", "x": 0.5}).text
    assert "Changed since you made it" not in notes
    notes = c.post(f"/candidates/{cid}/framing", data={"shape": "9:16", "x": 0.2}).text
    assert "Changed since you made it" in notes
    notes = c.post(f"/candidates/{cid}/look", data={"base": "bold"}).text
    assert "Changed since you made it" in notes


def test_save_as_our_look(settings: Settings, tmp_path: Path, still: list[float]) -> None:
    _, cid, c = approved(settings, tmp_path)
    c.post(f"/candidates/{cid}/look", data={"base": "warm"})
    c.post(f"/candidates/{cid}/look", data={"base": "warm", "caps": "true"})
    c.post(f"/candidates/{cid}/look/save-as", data={"name": "Christmas"})
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            row = session.query(LookRow).one()
            assert row.name == "Christmas"
            assert row.style == BUILT_IN["warm"].tweaked({"caps": True}).model_dump(mode="json")
            saved = row.id
    finally:
        engine.dispose()
    assert candidate(settings, cid).look == {"base": f"saved:{saved}", "tweaks": {}}
    other = candidate_id(settings, 56, 59)
    c.post(f"/candidates/{other}/decide", data={"action": "approve"})
    c.post(f"/candidates/{other}/look", data={"base": f"saved:{saved}"})
    assert candidate(settings, other).look == {"base": f"saved:{saved}", "tweaks": {}}


def fake_render(monkeypatch: pytest.MonkeyPatch, made: list[VerticalClip]) -> None:
    def render(ffmpeg, ffprobe, clip, vertical, dest, draft=False):  # type: ignore[no-untyped-def]
        made.append(clip)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"draft" if draft else b"mp4")
        time.sleep(0.05)
        return dest

    monkeypatch.setattr("churchclips.web.routes.vertical.render_vertical", render)
    monkeypatch.setattr("churchclips.web.routes.vertical.find_ffmpeg", lambda s: Path("ffmpeg"))


def wait_for(done, seconds: float = 3.0) -> None:  # type: ignore[no-untyped-def]
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def test_a_draft(
    settings: Settings, tmp_path: Path, still: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, cid, c = approved(settings, tmp_path)
    made: list[VerticalClip] = []
    fake_render(monkeypatch, made)
    first = c.post(f"/candidates/{cid}/draft").text
    again = c.post(f"/candidates/{cid}/draft").text
    assert (
        re.findall(r"/jobs/\d+|draft-job-\d+", first)[:1]
        == re.findall(r"/jobs/\d+|draft-job-\d+", again)[:1]
    )
    draft = settings.paths.data_dir / "previews" / f"{cid}.mp4"
    wait_for(draft.is_file)
    wait_for(lambda: "<video" in c.get(f"/candidates/{cid}/draft").text)
    assert len(made) == 1
    assert c.get(f"/candidates/{cid}/draft.mp4").content == b"draft"
    assert candidate(settings, cid).made_from is None  # a draft isn't a made clip
    c.post(f"/candidates/{cid}/framing", data={"x": 0.1})
    c.post(f"/candidates/{cid}/draft")
    wait_for(lambda: len(made) == 2)
    assert [p.name for p in draft.parent.iterdir()] == [f"{cid}.mp4"]  # replaced, not added


def test_the_section(settings: Settings, tmp_path: Path, still: list[float]) -> None:
    sermon_id, cid, c = approved(settings, tmp_path)
    section = (
        c.get(f"/sermons/{sermon_id}").text.split(f'id="cand-{cid}"')[1].split("</article>")[0]
    )
    assert "Share-ready clip" in section and "Vertical clip (9:16)" not in section
    assert 'name="crop_x"' not in section
    window = re.search(r'<div class="window"[^>]*>', section)
    assert window and 'tabindex="0"' in window.group(0) and "aria-label=" in window.group(0)
    for slider in re.findall(r'<input type="range"[^>]*>', section):
        name = re.search(r'name="(\w+)"', slider).group(1)  # type: ignore[union-attr]
        assert "aria-label=" in slider or f'for="{name}-{cid}"' in section
    for shape in ("9:16", "4:5", "1:1", "16:9"):
        assert f'value="{shape}"' in section
    for look in ("Classic", "Bold", "Clean", "Boxed", "Warm"):
        assert look in section
    assert "Play a draft" in section and "Make it" in section and "Save as our look" in section


def test_older_framing_and_looks_in_the_render(
    settings: Settings, tmp_path: Path, still: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    sermon_id, cid, c = approved(settings, tmp_path)
    set_row(settings, cid, crop_x=0.2)  # framed with the slider before this release
    section = c.get(f"/sermons/{sermon_id}").text.split(f'id="cand-{cid}"')[1]
    assert 'data-x="0.2"' in section
    set_row(settings, cid, look={"base": "boxed", "tweaks": {"caps": True}})
    made: list[VerticalClip] = []
    fake_render(monkeypatch, made)
    c.post(f"/candidates/{cid}/vertical/render")
    wait_for(lambda: len(made) == 1)
    assert made[0].framing.x == 0.2
    assert made[0].look.caps and made[0].look.text == BUILT_IN["boxed"].text


def test_a_removed_saved_look_keeps_the_clips_preview_and_tweaks(
    settings: Settings, tmp_path: Path, still: list[float]
) -> None:
    _, cid, c = approved(settings, tmp_path)
    c.post(f"/candidates/{cid}/look", data={"base": "warm"})
    c.post(f"/candidates/{cid}/look", data={"base": "warm", "caps": "true"})
    c.post(f"/candidates/{cid}/look/save-as", data={"name": "Ours"})
    c.post(f"/candidates/{cid}/look", data={"caps": "true"})
    saved = candidate(settings, cid).look
    assert saved is not None and saved["base"].startswith("saved:")
    set_row(settings, cid, look={"base": saved["base"], "tweaks": {"size": 130}})
    c.post(f"/settings/looks/{saved['base'].split(':')[1]}/delete")

    picture_of(c.get(f"/candidates/{cid}/preview.jpg"))  # drawn in the default look
    # The page shows "Your default" for the removed look, so its first change sends base="".
    assert c.post(f"/candidates/{cid}/look", data={"base": "", "caps": "true"}).status_code == 200
    assert (candidate(settings, cid).look or {}).get("tweaks") == {"size": 130, "caps": True}
    assert c.get(f"/candidates/{cid}/preview.jpg", params={"base": "saved:999"}).status_code == 422


def test_captions_and_title_can_be_left_out_of_one_clip(
    settings: Settings, tmp_path: Path, still: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    sermon_id, cid, c = approved(settings, tmp_path)
    made_with: list[tuple[bool, bool]] = []

    def render(ffmpeg, ffprobe, clip, vertical, dest, draft=False):  # type: ignore[no-untyped-def]
        made_with.append((vertical.captions, vertical.title))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"clip")
        return dest

    fake_render(monkeypatch, [])
    monkeypatch.setattr("churchclips.web.routes.vertical.render_vertical", render)
    c.post(f"/candidates/{cid}/vertical/render")
    wait_for(lambda: candidate(settings, cid).made_from is not None)

    url = f"/candidates/{cid}/preview.jpg"
    whole = c.get(url).content
    without_title = c.get(url, params={"show_title": "false"}).content
    assert without_title != whole
    assert candidate(settings, cid).show_title is None  # a preview saves nothing

    look = f"/candidates/{cid}/look"
    same = c.post(look, data={"show_captions": "true", "show_title": "true"}).text
    assert candidate(settings, cid).show_title is None  # as the setting: no choice kept
    assert "Changed since you made it" not in same
    notes = c.post(look, data={"show_captions": ["false", "true"], "show_title": "false"}).text
    row = candidate(settings, cid)
    assert (row.show_captions, row.show_title) == (None, False)
    assert "Changed since you made it" in notes
    assert c.get(url).content == without_title
    page = c.get(f"/sermons/{sermon_id}").text
    page = page.split(f'id="cand-{cid}"')[1].split("</article>")[0]
    assert re.search(r'type="checkbox" name="show_captions" value="true" checked', page)
    assert not re.search(r'type="checkbox" name="show_title" value="true" checked', page)

    c.post(look, data={"show_captions": "false"})
    c.post(f"/candidates/{cid}/vertical/render")
    wait_for(lambda: len(made_with) == 2)
    assert made_with == [(True, True), (False, False)]


def test_a_clip_can_have_a_title_when_the_setting_is_off(
    settings: Settings, tmp_path: Path, still: list[float]
) -> None:
    off = settings.vertical.model_copy(update={"title": False})
    settings = settings.model_copy(update={"vertical": off})
    _, cid, c = approved(settings, tmp_path)
    url = f"/candidates/{cid}/preview.jpg"
    plain = c.get(url).content
    c.post(f"/candidates/{cid}/look", data={"show_title": "true"})
    assert candidate(settings, cid).show_title is True
    assert c.get(url).content != plain


def test_captions_and_title_are_chosen_before_approving(
    settings: Settings, tmp_path: Path, still: list[float]
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    words_for_seeded(settings)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)

    def ticked(html: str) -> list[str]:
        card = html.split(f'id="cand-{cid}"')[1].split("</article>")[0]
        assert card.count('type="checkbox" name="show_captions"') == 1  # in one place at a time
        return re.findall(r'type="checkbox" name="(show_\w+)" value="true" checked', card)

    assert ticked(c.get(f"/sermons/{sermon_id}").text) == ["show_captions", "show_title"]
    sent = {"show_captions": "false", "show_title": ["false", "true"]}
    assert c.post(f"/candidates/{cid}/look", data=sent).status_code == 200
    row = candidate(settings, cid)
    assert (row.show_captions, row.show_title, row.status) == (False, None, "proposed")
    nudged = c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": -1}).text
    assert ticked(nudged) == ["show_title"]
    c.post(f"/candidates/{cid}/reset")
    approved_card = c.post(f"/candidates/{cid}/decide", data={"action": "approve"}).text
    assert "Share-ready clip</summary>" in approved_card
    assert ticked(approved_card) == ["show_title"]  # the choice comes along
