"""Shapes, zoom and position of the window cut from the sermon video."""

from __future__ import annotations

import itertools

import pytest

from churchclips.vertical.framing import (
    SHAPES,
    Framing,
    enlargement,
    out_size,
    window_for,
    window_fraction,
)

SOURCES = [(1920, 1080), (1280, 720), (3840, 2160), (1080, 1920), (1440, 1080)]


@pytest.mark.parametrize(
    ("source", "shape", "zoom", "x", "y"),
    list(
        itertools.product(SOURCES, list(SHAPES), [1.0, 1.5, 2.0], [0.0, 0.5, 1.0], [0.0, 0.5, 1.0])
    ),
)
def test_the_window_has_the_shape_and_stays_inside_the_frame(
    source: tuple[int, int], shape: str, zoom: float, x: float, y: float
) -> None:
    sw, sh = source
    w, h = SHAPES[shape]
    crop = window_for(sw, sh, Framing(shape=shape, zoom=zoom, x=x, y=y))
    assert abs(crop.width * h / w - crop.height) <= 2  # the shape, give or take rounding
    assert crop.width % 2 == crop.height % 2 == crop.x % 2 == crop.y % 2 == 0
    assert crop.x >= 0 and crop.x + crop.width <= sw
    assert crop.y >= 0 and crop.y + crop.height <= sh


def test_at_zoom_one_the_window_is_the_largest_that_fits() -> None:
    assert window_for(1920, 1080, Framing()).height == 1080  # 9:16 uses the full height
    assert window_for(1080, 1920, Framing()).width == 1080  # a phone video, whole
    assert window_for(1080, 1920, Framing()).height == 1920
    wide = window_for(1080, 1920, Framing(shape="16:9"))
    assert (wide.width, wide.height) == (1080, 608)
    assert wide.y == (1920 - 608) // 2  # centered on y = 0.5


def test_zoom_narrows_the_window_around_its_center() -> None:
    whole = window_for(1920, 1080, Framing())
    zoomed = window_for(1920, 1080, Framing(zoom=2.0))
    assert zoomed.width == pytest.approx(whole.width / 2, abs=2)
    assert zoomed.x + zoomed.width / 2 == pytest.approx(960, abs=2)
    assert zoomed.y + zoomed.height / 2 == pytest.approx(540, abs=2)


def test_the_window_matches_the_old_crop_at_the_old_defaults() -> None:
    for sw, sh, x in [(1920, 1080, 0.0), (1920, 1080, 1.0), (1920, 1080, 0.37), (1921, 1081, 0.3)]:
        crop = window_for(sw, sh, Framing(x=x))
        assert crop.filter() == f"crop={crop.width}:{crop.height}:{crop.x}:0"
    assert window_for(1920, 1080, Framing(x=1.0)).x == 1920 - 608


def test_out_of_range_values_are_kept_in_range() -> None:
    f = Framing.from_json({"shape": "7:3", "zoom": 9, "x": -1, "y": 4, "extra": True})
    assert (f.shape, f.zoom, f.x, f.y) == ("9:16", 2.0, 0.0, 1.0)
    assert Framing.from_json(None) == Framing()
    assert Framing.from_json(Framing(shape="4:5", zoom=1.3).to_json()) == Framing(
        shape="4:5", zoom=1.3
    )


def test_output_sizes() -> None:
    assert [out_size(s) for s in SHAPES] == [(1080, 1920), (1080, 1350), (1080, 1080), (1920, 1080)]


def test_enlargement() -> None:
    assert enlargement(1920, 1080, Framing()) == pytest.approx(1080 / 608, rel=0.01)
    assert enlargement(1920, 1080, Framing(zoom=2.0)) == pytest.approx(2 * 1080 / 608, rel=0.02)
    assert enlargement(3840, 2160, Framing()) < 1


def test_window_fraction() -> None:
    assert window_fraction(1920, 1080) == pytest.approx(608 / 1920)
    assert window_fraction(1920, 1080, Framing(shape="16:9")) == 1.0
    assert window_fraction(1920, 1080, Framing(zoom=2.0)) == pytest.approx(304 / 1920, abs=0.002)


# --- a clip's framing, and the finished file -------------------------------------------------

import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
from dataclasses import replace  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from churchclips.core.settings import VerticalSettings  # noqa: E402
from churchclips.export.cutlist import clip_filename  # noqa: E402
from churchclips.vertical.captions import CaptionWord  # noqa: E402
from churchclips.vertical.render import (  # noqa: E402
    VerticalClip,
    build_command,
    fingerprint,
    probe_size,
    render_vertical,
)
from churchclips.vertical.service import framing_of  # noqa: E402
from churchclips.vertical.tracking import Track  # noqa: E402

FFMPEG = shutil.which("ffmpeg")


def steady(text: str, step: float = 0.4) -> list[CaptionWord]:
    return [CaptionWord(w, i * step, i * step + 0.3) for i, w in enumerate(text.split())]


def a_clip(tmp_path: Path, framing: Framing, track: Track | None = None) -> VerticalClip:
    return VerticalClip(
        tmp_path / "in.mp4", 10.0, 40.0, framing, steady("Grace comes first."), "Title", track
    )


def command_for(tmp_path: Path, clip: VerticalClip, size: tuple[int, int] = (1920, 1080)) -> str:
    return " ".join(
        build_command(Path("ffmpeg"), clip, size, VerticalSettings(), tmp_path, tmp_path / "o.mp4")
    )


def test_the_command_crops_and_scales_to_the_shape(tmp_path: Path) -> None:
    cmd = command_for(tmp_path, a_clip(tmp_path, Framing(shape="4:5", zoom=1.5)))
    crop = window_for(1920, 1080, Framing(shape="4:5", zoom=1.5))
    assert f"{crop.filter()},scale=1080:1350" in cmd
    cmd = command_for(tmp_path, a_clip(tmp_path, Framing(shape="16:9")))
    assert "crop=1920:1080:0:0,scale=1920:1080" in cmd


def test_following_moves_a_zoomed_window_across_only(tmp_path: Path) -> None:
    track = Track([0.0, 30.0], [0.0, 1.0], 1.0)  # from one edge to the other
    framing = Framing(zoom=1.5, y=0.2)
    cmd = command_for(tmp_path, a_clip(tmp_path, framing, track))
    crop = window_for(1920, 1080, framing)
    assert f"crop@follow={crop.width}:{crop.height}:" in cmd
    assert cmd.split("crop@follow=")[1].split(",")[0].endswith(f":{crop.y}")
    xs = [
        int(line.split(" x ")[1].rstrip(";"))
        for line in (tmp_path / "follow.cmd").read_text(encoding="utf-8").splitlines()
    ]
    assert min(xs) == 0 and max(xs) == 1920 - crop.width


def test_file_names_say_the_shape_unless_it_is_9_by_16() -> None:
    c = SimpleNamespace(title="Grace comes first")
    assert clip_filename(3, c) == "03-grace-comes-first.mp4"  # type: ignore[arg-type]
    names = [clip_filename(3, c, s) for s in SHAPES]  # type: ignore[arg-type]
    assert names == [
        "03-grace-comes-first.mp4",
        "03-grace-comes-first-4x5.mp4",
        "03-grace-comes-first-1x1.mp4",
        "03-grace-comes-first-16x9.mp4",
    ]


def test_the_fingerprint_changes_with_what_shapes_the_file(tmp_path: Path) -> None:
    base = a_clip(tmp_path, Framing())
    settings = VerticalSettings()
    first = fingerprint(base, settings)
    assert fingerprint(replace(base), VerticalSettings()) == first
    changed = [
        fingerprint(replace(base, start=10.5), settings),
        fingerprint(replace(base, end=39.0), settings),
        fingerprint(replace(base, framing=Framing(zoom=1.2)), settings),
        fingerprint(replace(base, framing=Framing(shape="1:1")), settings),
        fingerprint(replace(base, words=steady("Grace came first.")), settings),
        fingerprint(replace(base, title="Another"), settings),
        fingerprint(replace(base, follow=True), settings),
        fingerprint(base, VerticalSettings(captions=False)),
        fingerprint(base, VerticalSettings(end_card_line1="Come and see")),
        fingerprint(base, VerticalSettings(normalize_loudness=False)),
    ]
    assert first not in changed and len(set(changed)) == len(changed)
    # the path a followed window takes is worked out from the rest, so it isn't part of it
    assert fingerprint(replace(base, track=Track([0.0], [0.4], 1.0)), settings) == first


def test_a_clips_framing_falls_back_to_the_sermons_then_the_default() -> None:
    def clip(**kw: object) -> SimpleNamespace:
        sermon = SimpleNamespace(
            last_framing=kw.get("last_framing"), last_crop_x=kw.get("last_crop_x")
        )
        return SimpleNamespace(
            framing=kw.get("framing"), crop_x=kw.get("crop_x"), run=SimpleNamespace(sermon=sermon)
        )

    assert framing_of(clip()) == Framing()  # type: ignore[arg-type]
    assert framing_of(clip(last_crop_x=0.2)) == Framing(x=0.2)  # type: ignore[arg-type]
    last = {"shape": "4:5", "zoom": 1.4, "x": 0.3, "y": 0.4}
    assert framing_of(clip(last_framing=last, last_crop_x=0.2)) == Framing.from_json(last)  # type: ignore[arg-type]
    assert framing_of(clip(crop_x=0.7, last_framing=last)) == Framing(x=0.7)  # type: ignore[arg-type]
    own = {"shape": "1:1", "zoom": 2, "x": 0.1, "y": 0.9}
    assert framing_of(clip(framing=own, crop_x=0.7)) == Framing.from_json(own)  # type: ignore[arg-type]


@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not on PATH")
def test_a_real_4_by_5_clip(tmp_path: Path) -> None:
    ffmpeg = Path(FFMPEG or "ffmpeg")
    ffprobe = ffmpeg.with_name("ffprobe.exe" if ffmpeg.suffix == ".exe" else "ffprobe")
    source = tmp_path / "src.mp4"
    subprocess.run(
        [
            str(ffmpeg), "-v", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=330", "-t", "6", "-c:v", "libx264",
            "-c:a", "aac", "-shortest", str(source),
        ],
        check=True,
    )  # fmt: skip
    clip = VerticalClip(source, 1.0, 4.0, Framing(shape="4:5", zoom=1.3), steady("Amen."), "T")
    out = render_vertical(
        ffmpeg, ffprobe, clip, VerticalSettings(end_card_seconds=1.0), tmp_path / "v.mp4"
    )
    probe = json.loads(
        subprocess.run(
            [str(ffprobe), "-v", "error", "-show_entries", "stream=codec_type,width,height",
             "-of", "json", str(out)],
            capture_output=True, text=True, check=True,
        ).stdout
    )  # fmt: skip
    video = next(s for s in probe["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (1080, 1350)


def test_a_draft_is_as_large_as_the_finished_clip(tmp_path: Path) -> None:
    clip = a_clip(tmp_path, Framing(shape="4:5"))
    cmd = " ".join(
        build_command(
            Path("ffmpeg"), clip, (1920, 1080), VerticalSettings(), tmp_path, tmp_path / "d.mp4",
            draft=True,
        )
    )  # fmt: skip
    assert "scale=1080:1350:" in cmd and cmd.count("scale=") == 1  # its captions stay sharp


@pytest.mark.parametrize(
    ("stream", "size"),
    [
        ({"width": 1920, "height": 1080}, (1920, 1080)),
        ({"width": 1920, "height": 1080, "side_data_list": [{"rotation": -90}]}, (1080, 1920)),
        ({"width": 1920, "height": 1080, "side_data_list": [{"rotation": 180}]}, (1920, 1080)),
        ({"width": 1920, "height": 1080, "tags": {"rotate": "270"}}, (1080, 1920)),
    ],
)
def test_the_size_is_the_picture_as_shown(
    monkeypatch: pytest.MonkeyPatch, stream: dict, size: tuple[int, int]
) -> None:
    # A phone records upright video as a wide picture marked "turn this"; ffmpeg turns it.
    out = json.dumps({"streams": [stream]})
    monkeypatch.setattr(
        "churchclips.vertical.render.subprocess.run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=out, stderr=""),
    )
    assert probe_size(Path("ffprobe"), Path("v.mov")) == size
