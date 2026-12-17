from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from churchclips.core.database import make_engine, make_session_factory
from churchclips.core.models import Sermon, Transcript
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
from churchclips.vertical.framing import OUT_H, OUT_W, crop_for
from churchclips.vertical.render import VerticalClip, build_command, render_vertical
from churchclips.web.app import create_app
from tests.test_web import candidate, candidate_id, second_run, seed

FFMPEG = shutil.which("ffmpeg")


def words(*spec: tuple[str, float, float]) -> list[CaptionWord]:
    return [CaptionWord(t, a, b) for t, a, b in spec]


def steady(text: str, step: float = 0.4) -> list[CaptionWord]:
    return [CaptionWord(w, i * step, i * step + 0.3) for i, w in enumerate(text.split())]


# --- framing -----------------------------------------------------------------------------


def test_crop_is_a_full_height_9_by_16_window() -> None:
    c = crop_for(1920, 1080, 0.5)
    assert (c.width, c.height, c.x) == (608, 1080, 656)
    assert c.filter() == "crop=608:1080:656:0"
    assert crop_for(1280, 720, 0.5).width % 2 == 0 and crop_for(1280, 720, 0.5).width in (404, 406)


def test_crop_stays_inside_the_frame() -> None:
    assert crop_for(1920, 1080, 0.0).x == 0
    assert crop_for(1920, 1080, 1.0).x == 1920 - 608
    assert crop_for(1920, 1080, 7.0).x == 1920 - 608  # clamped
    assert crop_for(1921, 1081, 0.3).x % 2 == 0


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
    clip = VerticalClip(tmp_path / "in.mp4", 10.0, 40.0, 0.5, steady("Grace comes first."), "Title")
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
    clip = VerticalClip(source, 2.0, 6.0, 0.3, steady("Grace comes first. Amen."), "Test")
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
    assert "Vertical clip (9:16)" not in c.get(f"/sermons/{sermon_id}").text
    card = c.post(f"/candidates/{cid}/decide", data={"action": "approve"}).text
    assert "Vertical clip (9:16)" in card
    assert "Have you ever met a lighthouse keeper?" in card  # caption words box
    assert 'value="The lighthouse keeper"' in card  # title, editable


def test_crop_title_and_caption_fixes_are_saved(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    words_for_seeded(settings)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    c.post(f"/candidates/{cid}/vertical", data={"crop_x": "0.42"})
    assert candidate(settings, cid).crop_x == pytest.approx(0.42)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            assert session.get(Sermon, sermon_id).last_crop_x == pytest.approx(0.42)  # type: ignore[union-attr]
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
    assert clip.title == "The lighthouse keeper" and clip.crop_center == 0.5
    assert clip.words[0].text == "Have" and clip.words[0].start == pytest.approx(0.25)
    out = settings.paths.data_dir / "exports" / f"synthetic-sermon-{sermon_id}" / "vertical"
    # the other run's clip is first in the sermon, so this one is number 2, as in the cut list
    assert (out / "02-the-lighthouse-keeper.mp4").is_file()
    cut_list = json.loads(c.get(f"/sermons/{sermon_id}/clips.json").text)["clips"]
    assert [x["file"] for x in cut_list][1] == "02-the-lighthouse-keeper.mp4"
    card = c.post(f"/candidates/{cid}/vertical", data={"title": "The lighthouse keeper"}).text
    assert "Made:" in card and "02-the-lighthouse-keeper.mp4" in card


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
