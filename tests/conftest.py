from __future__ import annotations

from pathlib import Path

import pytest

from churchclips.core.settings import Settings, settings_from_dict


@pytest.fixture(autouse=True)
def _isolated(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """Keep tests away from the developer's own config, key and working folder."""
    monkeypatch.delenv("CHURCHCLIPS_CONFIG", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    # A second net under the ones below: the home folder itself is a temporary one, so
    # nothing in a test can reach the real ~/Movies or ~/Library, whatever it imports.
    fake_home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    # Never look at (or download into) the real models folder.
    monkeypatch.setattr(
        "churchclips.core.settings.default_models_dir", lambda: tmp_path / "app-models"
    )
    monkeypatch.setattr("churchclips.core.settings.default_data_dir", lambda: tmp_path / "data")

    def no_keychain() -> None:
        raise RuntimeError("Tests never use the real keychain.")

    monkeypatch.setattr("keyring.get_keyring", no_keychain)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return settings_from_dict({"paths": {"data_dir": "data"}}, base_dir=tmp_path)
