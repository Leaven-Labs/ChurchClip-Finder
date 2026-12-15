from __future__ import annotations

from pathlib import Path

import pytest

from churchclips.core.settings import Settings, settings_from_dict


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep tests away from the developer's own config, key and working folder."""
    monkeypatch.delenv("CHURCHCLIPS_CONFIG", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    # Never look at (or download into) the real models folder.
    monkeypatch.setattr(
        "churchclips.core.settings.default_models_dir", lambda: tmp_path / "app-models"
    )
    monkeypatch.setattr("churchclips.core.settings.default_data_dir", lambda: tmp_path / "data")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return settings_from_dict({"paths": {"data_dir": "data"}}, base_dir=tmp_path)
