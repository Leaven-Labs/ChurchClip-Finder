from __future__ import annotations

from pathlib import Path

import pytest

from churchclips.core.settings import (
    Settings,
    SettingsError,
    anthropic_api_key,
    load_settings,
)


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_match_roadmap() -> None:
    s = Settings()
    assert (s.clips.min_seconds, s.clips.target_seconds, s.clips.max_seconds) == (20, 30, 45)
    assert (s.finder.candidates_proposed, s.finder.candidates_shown) == (15, 8)
    assert s.llm.provider == "anthropic"
    assert s.llm.anthropic.model == "claude-sonnet-5-5"
    assert s.llm.openai_compatible.base_url == "http://localhost:1234/v1"
    assert s.web.host == "127.0.0.1"
    price = s.llm.prices["claude-sonnet-5-5"]
    assert (price.input_per_mtok, price.output_per_mtok) == (2.0, 10.0)


def test_platform_data_folders() -> None:
    from churchclips.core.settings import data_dir_for

    home = Path("/home/x")
    assert data_dir_for("darwin", home) == home / "Movies" / "ChurchClips"
    assert data_dir_for("win32", home) == home / "Videos" / "ChurchClips"
    assert data_dir_for("linux", home) == home / "Videos" / "ChurchClips"


def test_tests_never_use_the_real_data_folder() -> None:
    assert Settings().paths.data_dir == Path.cwd() / "data"  # tmp_path, from conftest


def test_no_config_file_gives_defaults() -> None:
    assert load_settings() == Settings()


def test_loads_toml_and_resolves_relative_paths(tmp_path: Path) -> None:
    cfg = write(
        tmp_path / "my.toml",
        """
[paths]
data_dir = "store"

[clips]
max_seconds = 50

[llm]
provider = "openai_compatible"

[llm.openai_compatible]
model = "some-local-model"
""",
    )
    s = load_settings(cfg)
    assert s.paths.data_dir == tmp_path / "store"
    assert s.paths.database_path == tmp_path / "store" / "churchclips.db"
    assert s.clips.max_seconds == 50
    assert s.llm.provider == "openai_compatible"
    assert s.llm.openai_compatible.model == "some-local-model"
    assert s.config_file == cfg.resolve()


def test_config_found_via_env_var(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = write(tmp_path / "elsewhere.toml", "[web]\nport = 9000\n")
    monkeypatch.setenv("CHURCHCLIPS_CONFIG", str(cfg))
    assert load_settings().web.port == 9000


def test_config_found_in_working_folder(tmp_path: Path) -> None:
    write(tmp_path / "churchclips.toml", "[finder]\ncandidates_shown = 5\n")
    assert load_settings().finder.candidates_shown == 5


def test_example_config_is_valid() -> None:
    example = Path(__file__).parents[1] / "churchclips.example.toml"
    s = load_settings(example)
    assert s.llm.anthropic.model == Settings().llm.anthropic.model


@pytest.mark.parametrize(
    "toml",
    [
        '[llm.anthropic]\napi_key = "sk-ant-oops"\n',
        '[llm.openai_compatible]\napi-key = "x"\n',
        '[llm]\nsecret = "x"\n',
        'token = "x"\n',
    ],
)
def test_secrets_in_config_are_refused(tmp_path: Path, toml: str) -> None:
    cfg = write(tmp_path / "bad.toml", toml)
    with pytest.raises(SettingsError, match="ANTHROPIC_API_KEY"):
        load_settings(cfg)


def test_key_only_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    assert anthropic_api_key() is None
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert anthropic_api_key() == "from-env"


@pytest.mark.parametrize(
    "toml",
    [
        "[clips]\nmin_seconds = 40\nmax_seconds = 30\n",
        "[finder]\ncandidates_shown = 20\n",
        '[llm]\nprovider = "nope"\n',
        "[clips]\nmax_secs = 50\n",  # typo: unknown keys are refused
    ],
)
def test_invalid_settings_are_refused(tmp_path: Path, toml: str) -> None:
    cfg = write(tmp_path / "bad.toml", toml)
    with pytest.raises(SettingsError):
        load_settings(cfg)


def test_bad_toml_and_missing_file(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="not valid TOML"):
        load_settings(write(tmp_path / "broken.toml", "[clips\n"))
    with pytest.raises(SettingsError, match="not found"):
        load_settings(tmp_path / "missing.toml")
