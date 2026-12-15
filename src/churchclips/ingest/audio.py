"""Audio extraction with ffmpeg: any file ffmpeg reads -> 16 kHz mono 16-bit WAV.

faster-whisper is given samples from this WAV rather than the video itself: its own
PyAV decoder fails with current PyAV releases (M0 spike).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

from churchclips.core.settings import Settings

SAMPLE_RATE = 16_000

# Where Homebrew puts ffmpeg, for when PATH is minimal (e.g. launched from a GUI).
_FALLBACK_FFMPEG = (Path("/opt/homebrew/bin/ffmpeg"), Path("/usr/local/bin/ffmpeg"))


class AudioError(RuntimeError):
    """ffmpeg is missing, failed, or produced audio in an unexpected format."""


def bundled_ffmpeg() -> Path | None:
    """The ffmpeg inside the Mac app (Contents/Resources/ffmpeg), when running as the app."""
    if not getattr(sys, "frozen", False):
        return None
    name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    executable = Path(sys.executable).resolve()
    for folder in (
        executable.parents[1] / "Resources" / "ffmpeg",  # Contents/MacOS/.. on a Mac
        Path(getattr(sys, "_MEIPASS", executable.parent)) / "ffmpeg",
        executable.parent / "ffmpeg",
    ):
        if (folder / name).is_file():
            return folder / name
    return None


def find_ffmpeg(settings: Settings) -> Path:
    """ffmpeg from config, else the one inside the app, else PATH, else Homebrew's usual
    places."""
    configured = settings.transcribe.ffmpeg
    if configured is not None:
        if configured.is_file():
            return configured
        raise AudioError(f"ffmpeg not found at {configured} (transcribe.ffmpeg in the config).")
    bundled = bundled_ffmpeg()
    if bundled is not None:
        return bundled
    on_path = shutil.which("ffmpeg")
    if on_path:
        return Path(on_path)
    for candidate in _FALLBACK_FFMPEG:
        if candidate.is_file():
            return candidate
    raise AudioError(
        "ffmpeg not found. Install it (on a Mac: brew install ffmpeg) or set "
        "transcribe.ffmpeg in the config file."
    )


def extract_audio(video: Path, dest: Path, ffmpeg: Path) -> Path:
    """Write the video's audio to ``dest`` as 16 kHz mono 16-bit PCM WAV.

    Writes to a temporary file first, so an interrupted run never leaves a partial WAV
    that a later run would take for a finished one.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".partial.wav")
    cmd = [
        str(ffmpeg),
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(video),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-c:a",
        "pcm_s16le",
        str(tmp),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise AudioError(f"Could not run ffmpeg at {ffmpeg}: {exc}") from exc
    if result.returncode != 0:
        tmp.unlink(missing_ok=True)
        detail = result.stderr.strip().splitlines()[-1:] or ["no error output"]
        raise AudioError(f"ffmpeg could not extract audio from {video.name}: {detail[0]}")
    tmp.replace(dest)
    return dest


def load_wav(path: Path) -> np.ndarray:
    """Samples of a 16 kHz mono 16-bit WAV as float32 in [-1, 1)."""
    with wave.open(str(path), "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (SAMPLE_RATE, 1, 2):
            raise AudioError(
                f"{path.name}: expected 16 kHz mono 16-bit audio, got {w.getframerate()} Hz, "
                f"{w.getnchannels()} channel(s), {8 * w.getsampwidth()}-bit"
            )
        frames = w.readframes(w.getnframes())
    return np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()
