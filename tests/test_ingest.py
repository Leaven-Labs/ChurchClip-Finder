from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import numpy as np
import pytest

from churchclips.core.settings import Settings, settings_from_dict
from churchclips.ingest import (
    AudioError,
    extract_audio,
    file_sha256,
    find_ffmpeg,
    load_wav,
    wav_seconds,
)
from tests.helpers import write_wav


def test_file_sha256_matches_hashlib(tmp_path: Path) -> None:
    data = bytes(range(256)) * 50_000  # bigger than one read chunk
    f = tmp_path / "video.bin"
    f.write_bytes(data)
    assert file_sha256(f) == hashlib.sha256(data).hexdigest()


def test_configured_ffmpeg_must_exist(tmp_path: Path) -> None:
    s = settings_from_dict({"transcribe": {"ffmpeg": "nope/ffmpeg"}}, base_dir=tmp_path)
    with pytest.raises(AudioError, match=r"transcribe\.ffmpeg"):
        find_ffmpeg(s)


def test_missing_ffmpeg_explains_how_to_install(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setattr("churchclips.ingest.audio._FALLBACK_FFMPEG", (tmp_path / "no" / "ffmpeg",))
    with pytest.raises(AudioError, match="brew install ffmpeg"):
        find_ffmpeg(settings)


def test_load_wav_refuses_other_formats(tmp_path: Path) -> None:
    wav = write_wav(tmp_path / "stereo.wav", 0.5, rate=44_100, channels=2)
    with pytest.raises(AudioError, match="16 kHz mono"):
        load_wav(wav)


def test_load_wav_scales_to_float(tmp_path: Path) -> None:
    wav = write_wav(tmp_path / "ok.wav", 0.5)
    samples = load_wav(wav)
    assert samples.dtype == np.float32
    assert samples.shape == (8_000,)
    assert 0.25 < float(np.abs(samples).max()) < 0.35
    assert wav_seconds(wav) == pytest.approx(0.5)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_extract_audio_makes_16k_mono(settings: Settings, tmp_path: Path) -> None:
    source = write_wav(tmp_path / "in" / "source.wav", 1.5, rate=44_100, channels=2)
    dest = tmp_path / "out" / "audio.wav"
    assert extract_audio(source, dest, find_ffmpeg(settings)) == dest
    samples = load_wav(dest)
    assert len(samples) == pytest.approx(24_000, abs=200)
    assert not list(dest.parent.glob("*.partial.wav"))


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_extract_audio_reports_bad_input(settings: Settings, tmp_path: Path) -> None:
    bad = tmp_path / "not-a-video.mp4"
    bad.write_bytes(b"this is not media")
    dest = tmp_path / "out" / "audio.wav"
    with pytest.raises(AudioError, match="could not extract audio"):
        extract_audio(bad, dest, find_ffmpeg(settings))
    assert not dest.exists()
    assert not list(dest.parent.glob("*.wav"))
