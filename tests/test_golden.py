from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from churchclips.eval.golden import (
    GoldenError,
    golden_skeleton,
    load_golden_dir,
    load_golden_file,
)
from churchclips.segment import parse_timecode

HASH = "0123456789abcdef" * 4


def write(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("value", "seconds"),
    [
        ("00:12:04.5", 724.5),
        ("12:04.5", 724.5),
        ("1:02:03", 3723.0),
        ("95.25", 95.25),
        (95, 95.0),
        (12.5, 12.5),
    ],
)
def test_parse_timecode(value: str | float, seconds: float) -> None:
    assert parse_timecode(value) == pytest.approx(seconds)


@pytest.mark.parametrize("value", ["", "1:2:3:4", "12:75", "ab:cd", "-3", "1::2", "1:30.5:00"])
def test_parse_timecode_refuses(value: str) -> None:
    with pytest.raises(ValueError):
        parse_timecode(value)


def test_loads_a_golden_file(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        "2026-11-29.yaml",
        f"""
sermon: 2026-11-29
video_sha256: {HASH[:12].upper()}
clips:
  - start: "00:12:04.5"
    end: "00:12:36.0"
    note: "Short story with a clear turn"
  - start: 800
    end: 830
""",
    )
    golden = load_golden_file(path)
    assert golden.sermon == "2026-11-29"
    assert golden.video_sha256 == HASH[:12]
    assert [c.span for c in golden.clips] == [(724.5, 756.0), (800.0, 830.0)]
    assert golden.clips[1].note == ""
    assert golden.source == path


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            f"sermon: a\nvideo_sha256: {HASH}\nclips:\n  - {{start: 30, end: 20}}\n",
            "before it starts",
        ),
        (f"sermon: a\nvideo_sha256: {HASH}\nclips:\n  - {{start: '1:75', end: 20}}\n", "under 60"),
        ("sermon: a\nvideo_sha256: abc123\nclips: []\n", "12 hex"),
        (f"sermon: a\nvideo_sha256: {HASH}\nclip: []\n", "clip"),
        (f"sermon: a b\nvideo_sha256: {HASH}\n", "sermon"),
        (f"sermon: a\nvideo_sha256: {HASH}\nclips:\n  - {{start: 1, end: 30, why: x}}\n", "why"),
        ("- just a list\n", "expected keys"),
        ("sermon: [unclosed\n", "cannot read"),
    ],
)
def test_bad_golden_files_are_refused_with_the_file_name(
    tmp_path: Path, body: str, message: str
) -> None:
    path = write(tmp_path, "bad.yaml", body)
    with pytest.raises(GoldenError, match=message) as info:
        load_golden_file(path)
    assert "bad.yaml" in str(info.value)


def test_load_dir_sorted_and_unique(tmp_path: Path) -> None:
    write(tmp_path, "b.yaml", f"sermon: b\nvideo_sha256: {HASH}\n")
    write(tmp_path, "a.yml", f"sermon: a\nvideo_sha256: {HASH}\nclips: []\n")
    write(tmp_path, "README.md", "not yaml")
    assert [g.sermon for g in load_golden_dir(tmp_path)] == ["a", "b"]

    write(tmp_path, "c.yaml", f"sermon: a\nvideo_sha256: {HASH}\n")
    with pytest.raises(GoldenError, match="both"):
        load_golden_dir(tmp_path)


def test_missing_folder(tmp_path: Path) -> None:
    with pytest.raises(GoldenError, match="not found"):
        load_golden_dir(tmp_path / "nope")


def test_skeleton_is_a_valid_golden_file(tmp_path: Path) -> None:
    text = golden_skeleton("2026-12-06", HASH)
    assert 'sermon: "2026-12-06"\n' in text
    assert "video_sha256: 0123456789ab\n" in text
    assert yaml.safe_load(text)["clips"] == []
    golden = load_golden_file(write(tmp_path, "2026-12-06.yaml", text))
    assert golden.clips == []


def test_repository_golden_files_are_valid() -> None:
    """Whatever is committed in golden/ must load."""
    folder = Path(__file__).parents[1] / "golden"
    for golden in load_golden_dir(folder):
        assert golden.source is not None
        assert golden.source.stem == golden.sermon
