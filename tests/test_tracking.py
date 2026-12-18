from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from churchclips.core.database import make_engine, make_session_factory
from churchclips.core.models import CandidateRow
from churchclips.core.settings import Settings, VerticalSettings
from churchclips.vertical.faces import Face, detect
from churchclips.vertical.framing import Framing, window_fraction
from churchclips.vertical.render import VerticalClip, build_command
from churchclips.vertical.service import track_key
from churchclips.vertical.tracking import (
    ANALYSIS_W,
    MAX_SPEED,
    SAMPLE_FPS,
    Track,
    camera_path,
    follow_faces,
    sendcmd_script,
)
from churchclips.web.app import create_app
from tests.test_vertical import steady, words_for_seeded
from tests.test_web import candidate, candidate_id, seed

WINDOW = 608 / 1920


def face_at(share: float, size: float = 40) -> Face:
    return Face(share * ANALYSIS_W - size / 2, 100, size, size, 0.9)


# --- choosing the preacher's face ----------------------------------------------------------


def test_follows_the_face_nearest_to_where_he_was() -> None:
    samples = [
        [face_at(0.45), face_at(0.85)],  # a musician on the right
        [face_at(0.48), face_at(0.86)],
        [face_at(0.52)],
    ]
    targets, found = follow_faces(samples, start_center=0.45)
    assert targets == pytest.approx([0.45, 0.48, 0.52])
    assert found == 1.0


def test_ignores_a_far_face_then_reacquires_after_two_seconds() -> None:
    samples = [[face_at(0.4)], *[[face_at(0.8)] for _ in range(6)]]
    targets, found = follow_faces(samples, start_center=0.4)
    lost = [t is None for t in targets]
    assert lost[:5] == [False, True, True, True, True]  # 0.8 is too far: someone else
    assert targets[-1] == pytest.approx(0.8)  # lost for 2 s: take the nearest face again
    assert 0 < found < 1


def test_no_faces_at_all() -> None:
    targets, found = follow_faces([[], [], []], start_center=0.5)
    assert targets == [None, None, None] and found == 0.0


# --- moving like a camera operator ---------------------------------------------------------


def test_small_sways_inside_the_dead_zone_dont_move_the_window() -> None:
    sway = [0.50, 0.52, 0.48, 0.51, 0.49, 0.52, 0.50]
    path = camera_path(sway, 0.5, WINDOW)
    assert max(path) - min(path) < 0.005


def test_pans_toward_him_no_faster_than_the_speed_limit() -> None:
    targets = [0.3] * 2 + [0.7] * 20  # he walks across the stage
    path = camera_path(targets, 0.3, WINDOW)
    steps = np.diff(path)
    assert path[-1] > 0.6  # caught up, near him
    assert max(abs(steps)) <= MAX_SPEED / SAMPLE_FPS + 1e-9


def test_holds_still_while_he_is_lost_and_stays_inside_the_frame() -> None:
    path = camera_path([0.05, None, None, 0.02], 0.05, WINDOW)
    assert all(c >= WINDOW / 2 - 1e-9 for c in path)  # never past the left edge
    assert len(path) == 4


def test_track_interpolates_and_round_trips() -> None:
    tr = Track([0.0, 0.5, 1.0], [0.4, 0.5, 0.6], 0.9)
    assert tr.at(0.25) == pytest.approx(0.45)
    assert tr.at(5.0) == pytest.approx(0.6)
    assert Track.from_json(tr.to_json()) == tr


def test_sendcmd_script_has_a_position_per_frame_inside_the_frame() -> None:
    tr = Track([0.0, 1.0], [0.0, 1.0], 1.0)
    lines = sendcmd_script(tr, 1920, 608, seconds=1.0, fps=10, name="crop@follow").splitlines()
    assert len(lines) == 11
    assert lines[0] == "0.0000 crop@follow x 0;"
    assert lines[-1] == f"1.0000 crop@follow x {1920 - 608};"
    xs = [int(line.split()[-1].rstrip(";")) for line in lines]
    assert all(x % 2 == 0 and 0 <= x <= 1920 - 608 for x in xs) and xs == sorted(xs)


def test_render_command_moves_the_crop_along_the_track(tmp_path: Path) -> None:
    tr = Track([0.0, 30.0], [0.4, 0.6], 1.0)
    clip = VerticalClip(tmp_path / "in.mp4", 10.0, 40.0, Framing(), steady("Grace."), "T", tr)
    cmd = " ".join(
        build_command(
            Path("ffmpeg"), clip, (1920, 1080), VerticalSettings(), tmp_path, tmp_path / "o.mp4"
        )
    )
    assert "sendcmd=f=follow.cmd,crop@follow=608:1080:" in cmd
    script = (tmp_path / "follow.cmd").read_text(encoding="utf-8")
    assert script.startswith("0.0000 crop@follow x ")


def test_detector_runs_on_a_frame_without_faces() -> None:
    assert detect(np.zeros((540, 960, 3), np.uint8)) == []


# --- the review page -----------------------------------------------------------------------


def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), base_url="http://127.0.0.1")


def test_follow_switch_and_path_preview(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    words_for_seeded(settings)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    card = c.post(f"/candidates/{cid}/decide", data={"action": "approve"}).text
    assert (
        "Follow the speaker as they move" in card
        and "checked" in card.split("Follow the")[0][-400:]
    )

    off = c.post(f"/candidates/{cid}/vertical", data={"follow": "false"}).text
    assert candidate(settings, cid).follow_preacher is False
    assert "Reset framing" in off and "follow-preview" not in off

    # A stored path for the clip's current times and start shows as a preview.
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            r = session.get(CandidateRow, cid)
            assert r is not None
            key = track_key(r, window_fraction(1920, 1080))  # the size assumed for a fake video
            r.track = {"times": [0.0, 33.0], "centers": [0.4, 0.6], "found": 0.92, "key": key}
            r.follow_preacher = True
    finally:
        engine.dispose()
    page = c.get(f"/sermons/{sermon_id}").text
    assert "follow-preview" in page and "Found the speaker in 92% of the clip" in page
    assert 'data-x="0.4' in page and "Found the speaker in 92% of the clip" in page


def test_settings_page_has_the_follow_switch(settings: Settings) -> None:
    c = client(settings)
    assert 'name="v_follow_preacher" value="true" checked' in c.get("/settings").text
    c.post("/settings", data={"min_seconds": "20", "target_seconds": "40", "max_seconds": "60"})
    assert c.app.state.settings.vertical.follow_preacher is False  # type: ignore[attr-defined]
