from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from churchclips.core.config_file import settings_file, update_config
from churchclips.core.settings import Settings, SettingsError, load_settings
from churchclips.web.app import create_app


def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), base_url="http://127.0.0.1")


def test_settings_in_the_data_folder_are_found(tmp_path: Path) -> None:
    beside = tmp_path / "data" / "churchclips.toml"  # the test's default data folder
    beside.parent.mkdir()
    beside.write_text("[clips]\nmax_seconds = 60\n", encoding="utf-8")
    s = load_settings()
    assert s.clips.max_seconds == 60
    assert s.config_file == beside.resolve()
    (tmp_path / "churchclips.toml").write_text("[clips]\nmax_seconds = 50\n", encoding="utf-8")
    assert load_settings().clips.max_seconds == 50  # the working folder's file wins


def test_update_keeps_comments_and_other_settings(tmp_path: Path) -> None:
    path = tmp_path / "churchclips.toml"
    path.write_text(
        '# my notes\n[llm]\nprovider = "openai_compatible"  # LM Studio\n\n'
        "[clips]\nmax_seconds = 45 # old\n",
        encoding="utf-8",
    )
    s = update_config(path, {"clips": {"max_seconds": 60.0, "target_seconds": 40.0}})
    assert (s.clips.target_seconds, s.clips.max_seconds) == (40, 60)
    text = path.read_text(encoding="utf-8")
    assert "# my notes" in text and "# LM Studio" in text
    assert s.llm.provider == "openai_compatible"


def test_invalid_update_leaves_the_file_alone(tmp_path: Path) -> None:
    path = tmp_path / "churchclips.toml"
    path.write_text("[clips]\nmax_seconds = 45\n", encoding="utf-8")
    with pytest.raises(SettingsError):
        update_config(path, {"clips": {"min_seconds": 50.0}})  # longer than the max
    assert path.read_text(encoding="utf-8") == "[clips]\nmax_seconds = 45\n"
    assert not list(tmp_path.glob("*.partial"))


def test_new_file_gets_a_header(tmp_path: Path) -> None:
    path = tmp_path / "new" / "churchclips.toml"
    update_config(path, {"clips": {"max_seconds": 60.0}})
    assert path.read_text(encoding="utf-8").startswith("# ChurchClips Finder settings.")


def test_settings_page_saves_and_applies(settings: Settings, tmp_path: Path) -> None:
    c = client(settings)
    page = c.get("/settings").text
    assert 'name="max_seconds" value="45"' in page
    beside_data = str(Path(tmp_path.name) / "data" / "churchclips.toml")  # \\ on Windows
    assert f"{beside_data}</code>" in page  # saves beside the data
    saved = c.post(
        "/settings",
        data={"min_seconds": "20", "target_seconds": "40", "max_seconds": "60"},
    ).text
    assert "Saved." in saved and 'name="target_seconds" value="40"' in saved
    assert 'name="learn_from_decisions" value="true" >' in saved  # off unless ticked
    assert load_settings().clips.max_seconds == 60  # found again by the CLI
    assert c.app.state.settings.clips.max_seconds == 60  # applied without a restart  # type: ignore[attr-defined]

    learning = c.post(
        "/settings",
        data={
            "min_seconds": "20",
            "target_seconds": "40",
            "max_seconds": "60",
            "learn_from_decisions": "true",
        },
    ).text
    assert 'name="learn_from_decisions" value="true" checked>' in learning
    assert load_settings().finder.learn_from_decisions is True


def test_settings_page_refuses_impossible_lengths(settings: Settings, tmp_path: Path) -> None:
    c = client(settings)
    refused = c.post(
        "/settings", data={"min_seconds": "50", "target_seconds": "40", "max_seconds": "60"}
    ).text
    assert "Not saved" in refused and "min_seconds &lt;= target_seconds" in refused
    assert not (tmp_path / "data" / "churchclips.toml").exists()


def test_settings_file_prefers_the_config_in_use(tmp_path: Path) -> None:
    cfg = tmp_path / "elsewhere.toml"
    cfg.write_text("[clips]\nmax_seconds = 50\n", encoding="utf-8")
    assert settings_file(load_settings(cfg)) == cfg.resolve()
