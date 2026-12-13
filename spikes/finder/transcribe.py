# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "faster-whisper>=1.1",
#     "mlx-whisper>=0.4; sys_platform == 'darwin' and platform_machine == 'arm64'",
# ]
# ///
"""M0 spike (throwaway): transcribe one sermon with one engine and one model.

    uv run --script spikes/finder/transcribe.py VIDEO \
        --engine faster|mlx --model large-v3|large-v3-turbo

Writes spikes/finder/out/<sermon>/<engine>-<model>.json with word timings and timings
of the run itself. Audio is extracted once per file hash and cached in out/.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import json
import os
import platform
import re
import resource
import shutil
import subprocess
import time
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"

# Same initial prompt for every run, so the engines are compared fairly. Local names
# (church, preachers) go in the git-ignored out/vocabulary.txt, never in this file.
_VOCAB_FILE = OUT / "vocabulary.txt"
VOCABULARY = (
    _VOCAB_FILE.read_text().strip()
    if _VOCAB_FILE.exists()
    else "Jesus, God, Holy Spirit, Isaiah, Advent, gospel, grace, Paul, Corinthians, Philippians."
)

MLX_REPOS = {
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(8 * 1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def extract_audio(video: Path) -> Path:
    digest = file_hash(video)
    wav = OUT / "audio" / f"{digest[:16]}.wav"
    if wav.exists():
        return wav
    wav.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    tmp = wav.with_suffix(".tmp.wav")
    subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-i",
            str(video),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(tmp),
        ],
        check=True,
    )
    tmp.rename(wav)
    return wav


def audio_seconds(wav: Path) -> float:
    return (wav.stat().st_size - 44) / (16000 * 2)


def machine() -> dict:
    def sysctl(key: str) -> str:
        return subprocess.run(["sysctl", "-n", key], capture_output=True, text=True).stdout.strip()

    return {
        "chip": sysctl("machdep.cpu.brand_string"),
        "memory_gb": round(int(sysctl("hw.memsize") or 0) / 2**30),
        "cpu_cores": os.cpu_count(),
        "perf_cores": sysctl("hw.perflevel0.physicalcpu"),
        "os": platform.mac_ver()[0],
    }


def version(pkg: str) -> str | None:
    try:
        return md.version(pkg)
    except md.PackageNotFoundError:
        return None


def run_faster(wav: Path, model: str, device: str = "cpu") -> tuple[list[dict], float, float, dict]:
    from faster_whisper import WhisperModel

    threads = int(machine()["perf_cores"] or os.cpu_count() or 4)
    t0 = time.perf_counter()
    # CPU: int8. MPS (experimental CTranslate2 backend on the Apple GPU): float16.
    compute = "int8" if device == "cpu" else "float16"
    m = WhisperModel(model, device=device, compute_type=compute, cpu_threads=threads)
    load = time.perf_counter() - t0

    # Hand faster-whisper the samples: its PyAV decoder breaks with newer PyAV releases.
    import wave

    import numpy as np

    with wave.open(str(wav)) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768

    t0 = time.perf_counter()
    segments, _info = m.transcribe(
        audio, language="en", word_timestamps=True, initial_prompt=VOCABULARY, beam_size=5
    )
    words = [
        {"text": w.word, "start": w.start, "end": w.end, "prob": w.probability}
        for seg in segments  # lazy: the work happens while iterating
        for w in (seg.words or [])
    ]
    elapsed = time.perf_counter() - t0
    return (
        words,
        load,
        elapsed,
        {"device": device, "compute_type": compute, "cpu_threads": threads, "beam_size": 5},
    )


def run_mlx(wav: Path, model: str) -> tuple[list[dict], float, float, dict]:
    import mlx.core as mx
    import mlx_whisper
    from mlx_whisper.transcribe import ModelHolder

    repo = MLX_REPOS[model]
    t0 = time.perf_counter()
    ModelHolder.get_model(repo, mx.float16)
    load = time.perf_counter() - t0

    t0 = time.perf_counter()
    result = mlx_whisper.transcribe(
        str(wav),
        path_or_hf_repo=repo,
        language="en",
        word_timestamps=True,
        initial_prompt=VOCABULARY,
    )
    words = [
        {"text": w["word"], "start": w["start"], "end": w["end"], "prob": w.get("probability")}
        for seg in result["segments"]
        for w in seg.get("words", [])
    ]
    elapsed = time.perf_counter() - t0
    peak = getattr(mx, "get_peak_memory", None) or mx.metal.get_peak_memory
    # mlx-whisper decodes greedily (no beam search); noted in FINDINGS.
    return (
        words,
        load,
        elapsed,
        {
            "device": "gpu",
            "repo": repo,
            "dtype": "float16",
            "mlx_peak_memory_gb": round(peak() / 2**30, 2),
            "beam_size": None,
        },
    )


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("video", type=Path)
    p.add_argument("--engine", choices=["faster", "faster-mps", "mlx"], required=True)
    p.add_argument("--model", choices=["large-v3", "large-v3-turbo"], required=True)
    a = p.parse_args()

    video = a.video.expanduser().resolve()
    wav = extract_audio(video)
    secs = audio_seconds(wav)

    if a.engine == "mlx":
        words, load, elapsed, settings = run_mlx(wav, a.model)
    else:
        device = "mps" if a.engine == "faster-mps" else "cpu"
        words, load, elapsed, settings = run_faster(wav, a.model, device)

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # bytes on macOS
    out_dir = OUT / slug(video.stem)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{a.engine}-{a.model}.json"
    record = {
        "video": str(video),
        "audio_seconds": round(secs, 2),
        "engine": a.engine,
        "model": a.model,
        "settings": settings,
        "initial_prompt": VOCABULARY,
        "load_seconds": round(load, 2),
        "transcribe_seconds": round(elapsed, 2),
        "real_time_factor": round(elapsed / secs, 4),
        "peak_rss_gb": round(rss / 2**30, 2),
        "machine": machine(),
        "versions": {
            k: version(k) for k in ("faster-whisper", "ctranslate2", "mlx-whisper", "mlx")
        },
        "word_count": len(words),
        "words": words,
    }
    out.write_text(json.dumps(record, indent=1))
    print(
        f"{out.name}: {len(words)} words, load {load:.1f}s, "
        f"transcribe {elapsed:.1f}s for {secs / 60:.1f} min (RTF {elapsed / secs:.3f})"
    )


if __name__ == "__main__":
    main()
