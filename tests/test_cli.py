from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from churchclips import __version__
from churchclips.cli import app

runner = CliRunner()


def test_help_lists_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in ("transcribe", "find", "eval", "serve"):
        assert command in result.output


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


@pytest.mark.parametrize(
    ("args", "milestone"),
    [
        (["transcribe", "sermon.mp4"], "M1"),
        (["find", "sermon.mp4", "--provider", "anthropic"], "M3"),
        (["eval", "golden"], "M2"),
    ],
)
def test_placeholders_say_not_implemented(args: list[str], milestone: str) -> None:
    result = runner.invoke(app, args)
    assert result.exit_code == 1
    assert milestone in result.output


def test_bad_config_exits_with_message(tmp_path: Path) -> None:
    cfg = tmp_path / "bad.toml"
    cfg.write_text('[llm.anthropic]\napi_key = "x"\n', encoding="utf-8")
    result = runner.invoke(app, ["--config", str(cfg), "eval", "golden"])
    assert result.exit_code == 2
    assert "ANTHROPIC_API_KEY" in result.output
