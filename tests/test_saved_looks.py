"""The church's saved looks, its default look, and its own fonts."""

from __future__ import annotations

import html
import io
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from churchclips.core.config_file import settings_file
from churchclips.core.database import make_engine, make_session_factory
from churchclips.core.models import CandidateRow, LookRow
from churchclips.core.settings import Settings, load_settings
from churchclips.vertical import fonts
from churchclips.vertical.looks import BUILT_IN, CLASSIC, Look, look_of, save_look
from churchclips.web.app import create_app
from tests.test_web import candidate_id, seed, set_row

FONT = fonts.FONTS / "instrument-sans-latin-wght-normal.woff2"


def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), base_url="http://127.0.0.1")


def stored_looks(settings: Settings) -> list[tuple[int, str, dict]]:  # type: ignore[type-arg]
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            return [(r.id, r.name, r.style) for r in session.query(LookRow).order_by(LookRow.id)]
    finally:
        engine.dispose()


def a_look(settings: Settings, name: str, look: Look) -> int:
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            row = save_look(session, name, look)
            session.commit()
            return row.id
    finally:
        engine.dispose()


def clip_look(settings: Settings, cid: int) -> tuple[Look, str | None]:
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            c = session.get(CandidateRow, cid)
            assert c is not None
            path = settings_file(settings)
            current = load_settings(path) if path.is_file() else settings
            return look_of(c, current, session)
    finally:
        engine.dispose()


def test_saving_names_and_renaming(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    first = a_look(settings, "  Sunday   gold ", Look(text="#ffd700"))
    second = a_look(settings, "Sunday gold", Look(size=120))
    assert [n for _, n, _ in stored_looks(settings)] == ["Sunday gold", "Sunday gold 2"]
    c = client(settings)
    c.post(f"/settings/looks/{second}/rename", data={"name": "Youth"})
    page = c.post(f"/settings/looks/{first}/rename", data={"name": "Youth"}).text
    assert [n for _, n, _ in stored_looks(settings)] == ["Sunday gold", "Youth"]
    assert "That name is taken" in page
    page = c.post(f"/settings/looks/{first}/rename", data={"name": "<b>Bold</b>"}).text
    assert "&lt;b&gt;Bold&lt;/b&gt;" in page and "<b>Bold</b>" not in page


def test_the_default_look_is_saved_and_read_back(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    saved = a_look(settings, "Ours", Look(size=130))
    c = client(settings)
    c.post("/settings/looks/default", data={"look": "bold"})
    assert load_settings(settings_file(settings)).vertical.look == "bold"
    c.post("/settings/looks/default", data={"look": f"saved:{saved}"})
    assert load_settings(settings_file(settings)).vertical.look == f"saved:{saved}"
    cid = candidate_id(settings, 4, 9)
    assert clip_look(settings, cid) == (Look(size=130), None)
    assert c.post("/settings/looks/default", data={"look": "saved:999"}).status_code == 422
    assert c.post("/settings/looks/default", data={"look": "sparkly"}).status_code == 422


def test_a_deleted_default_and_a_deleted_base(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    saved = a_look(settings, "Ours", Look(size=130))
    other = a_look(settings, "Theirs", Look(size=70))
    cid = candidate_id(settings, 4, 9)
    set_row(settings, cid, look={"base": f"saved:{other}", "tweaks": {"caps": True}})
    c = client(settings)
    c.post("/settings/looks/default", data={"look": f"saved:{saved}"})
    assert clip_look(settings, cid) == (Look(size=70, caps=True), None)

    page = c.get("/settings").text
    assert "Used by 1 clip" in page  # asked before deleting
    c.post(f"/settings/looks/{other}/delete")
    look, note = clip_look(settings, cid)
    assert look == Look(size=130, caps=True)
    assert note == "The look this clip used was removed; it uses your default now."

    c.post(f"/settings/looks/{saved}/delete")
    look, note = clip_look(settings, cid)
    assert look == CLASSIC.tweaked({"caps": True})
    page = c.get("/settings").text
    assert "Your default look was removed; using Classic." in page


def test_a_clip_without_a_look_uses_the_default(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 4, 9)
    assert clip_look(settings, cid) == (CLASSIC, None)
    client(settings).post("/settings/looks/default", data={"look": "warm"})
    assert clip_look(settings, cid) == (BUILT_IN["warm"], None)
    set_row(settings, cid, look={"base": "clean", "tweaks": {"size": 999, "words": "two"}})
    assert clip_look(settings, cid) == (BUILT_IN["clean"].tweaked({"size": 160}), None)


def test_the_settings_page_offers_the_looks(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    a_look(settings, "Ours & theirs", Look(size=130))
    page = client(settings).get("/settings").text
    assert "Caption look" in page
    for name in ("Classic", "Bold", "Clean", "Boxed", "Warm", "Ours &amp; theirs"):
        assert name in page
    assert 'name="look" value="classic" checked' in page
    assert "Use only fonts your church has the right to use." in page
    sample = client(settings).get("/looks/sample.png?look=bold")
    assert sample.headers["content-type"] == "image/png"
    assert client(settings).get("/looks/sample.png?look=saved:999").status_code == 404


# --- your own font ----------------------------------------------------------------------------


def upload(c: TestClient, name: str, data: bytes):  # type: ignore[no-untyped-def]
    return c.post("/settings/fonts", files={"font": (name, io.BytesIO(data), "font/ttf")})


def test_an_own_font_is_kept_once(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    c = client(settings)
    data = FONT.read_bytes()
    page = upload(c, "OurFont.ttf", data).text
    upload(c, "copy.ttf", data)
    kept = list((settings.paths.data_dir / "fonts").iterdir())
    assert len(kept) == 1 and kept[0].suffix == ".ttf"
    own = [f for f in fonts.available() if f.key.startswith("own:")]
    assert len(own) == 1 and own[0].name == "Instrument Sans"
    assert "Instrument Sans" in page
    assert fonts.covers(own[0].key, "Grace")


@pytest.mark.parametrize(
    ("name", "data", "said"),
    [
        ("notes.ttf", b"just some text, not a font", "That file isn't a font this app can use."),
        ("big.ttf", b"\0" * (10 * 1024 * 1024 + 1), "A font file can be at most 10 MB."),
        ("font.woff2", b"wOF2", "Choose a TTF or OTF font file."),
    ],
)
def test_files_that_arent_usable_fonts_are_refused(
    settings: Settings, tmp_path: Path, name: str, data: bytes, said: str
) -> None:
    seed(settings, tmp_path)
    page = html.unescape(upload(client(settings), name, data).text)
    assert said in page
    folder = settings.paths.data_dir / "fonts"
    assert not folder.exists() or not any(folder.iterdir())


def test_removing_an_own_font(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    c = client(settings)
    upload(c, "OurFont.ttf", FONT.read_bytes())
    key = next(f.key for f in fonts.available() if f.key.startswith("own:"))
    cid = candidate_id(settings, 4, 9)
    set_row(settings, cid, look={"base": "classic", "tweaks": {"font": key}})
    assert "Used by 1 clip" in c.get("/settings").text
    c.post(f"/settings/fonts/{key}/delete")
    assert not any((settings.paths.data_dir / "fonts").iterdir())
    look, _ = clip_look(settings, cid)
    assert look.font == key  # kept, and drawn in the fallback, which the clip page says
    assert c.post("/settings/fonts/own:../../x/delete").status_code in (404, 422)


def test_a_sample_picture(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    picture = client(settings).get("/looks/sample.png?look=classic")
    image = Image.open(io.BytesIO(picture.content))
    assert image.width <= 400 and image.mode in ("RGB", "RGBA")


def test_choosing_the_default_redraws_the_page_htmx_can_pick(settings: Settings) -> None:
    # htmx cannot pick <body> out of a response (the browser's parser drops it), so a swap
    # that selects "body" leaves an empty page.
    page = client(settings).get("/settings").text
    radio = re.search(r'<input type="radio" name="look" value="classic"[^>]*>', page)
    assert radio is not None
    assert 'hx-select="main"' in radio.group(0) and 'hx-target="main"' in radio.group(0)
    assert 'hx-select="body"' not in page


def test_removing_a_look_one_clip_uses_reads_right(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    saved = a_look(settings, "Ours", Look(size=130))
    set_row(settings, candidate_id(settings, 4, 9), look={"base": f"saved:{saved}", "tweaks": {}})
    page = html.unescape(client(settings).get("/settings").text)
    assert "1 clip uses it" in page
