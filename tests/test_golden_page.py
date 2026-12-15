from __future__ import annotations

from pathlib import Path

import yaml
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from churchclips.cli import app as cli
from churchclips.core.settings import Settings
from churchclips.eval.golden import load_golden_dir
from churchclips.web.app import create_app
from tests.test_web import seed


def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), base_url="http://127.0.0.1")


def test_golden_folder_defaults_to_the_data_folder(settings: Settings) -> None:
    assert settings.paths.golden_path == settings.paths.data_dir / "golden"


def test_index_lists_sermons_and_hides_finder_suggestions(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    c = client(settings)
    index = c.get("/golden").text
    assert "Synthetic sermon" in index and f'href="/golden/{sermon_id}"' in index
    assert "never in the code repository" in index
    page = c.get(f"/golden/{sermon_id}").text
    assert "Start here" in page and "End here" in page
    assert "The lighthouse keeper" not in page  # no finder candidates in view
    assert "No clips marked for this sermon yet" in page


def test_add_and_remove_clips(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    c = client(settings)
    later = c.post(
        f"/golden/{sermon_id}/clips",
        data={"start": "2:00", "end": "2:30.5", "note": "Clear turn; lands well"},
    ).text
    assert "Clear turn; lands well" in later and "30.5 s" in later
    c.post(f"/golden/{sermon_id}/clips", data={"start": "00:00:22.8", "end": "55"})

    (golden,) = load_golden_dir(settings.paths.golden_path)
    assert golden.sermon == "synthetic-sermon"
    assert golden.video_sha256 == "ab" * 6
    assert [c.span for c in golden.clips] == [(22.8, 55.0), (120.0, 150.5)]  # time order
    data = yaml.safe_load(golden.source.read_text(encoding="utf-8"))  # type: ignore[union-attr]
    assert data["clips"][1] == {
        "start": "00:02:00.0",
        "end": "00:02:30.5",
        "note": "Clear turn; lands well",
    }

    removed = c.post(f"/golden/{sermon_id}/clips/0/delete").text
    assert "00:00:22.8" not in removed
    (golden,) = load_golden_dir(settings.paths.golden_path)
    assert [c.span for c in golden.clips] == [(120.0, 150.5)]


def test_bad_clips_are_not_saved(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    c = client(settings)
    backwards = c.post(f"/golden/{sermon_id}/clips", data={"start": "1:00", "end": "0:30"}).text
    assert "Not saved" in backwards and "before it starts" in backwards
    nonsense = c.post(f"/golden/{sermon_id}/clips", data={"start": "soon", "end": "1:00"}).text
    assert "Not saved" in nonsense
    too_late = c.post(f"/golden/{sermon_id}/clips", data={"start": "6:30", "end": "7:00"}).text
    assert "ends after the sermon" in too_late
    assert not settings.paths.golden_path.exists() or not load_golden_dir(
        settings.paths.golden_path
    )


def test_sentences_for_the_now_saying_line(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    sentences = client(settings).get(f"/golden/{sermon_id}/sentences.json").json()
    assert sentences[4] == [23.0, 28.0, "Have you ever met a lighthouse keeper?"]


def test_eval_reads_the_golden_folder_by_default(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    client(settings).post(f"/golden/{sermon_id}/clips", data={"start": "0:20", "end": "0:50"})
    result = CliRunner().invoke(cli, ["eval"])
    assert result.exit_code == 0, result.output
    assert "synthetic-sermon" in result.output
