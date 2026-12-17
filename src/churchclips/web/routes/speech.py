"""The Speech page: which model turns the sermon into words, and the names it should know."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from churchclips.core.config_file import settings_file, update_config
from churchclips.core.settings import SettingsError, TranscribeSettings
from churchclips.transcribe import (
    TranscriptionError,
    get_transcriber,
    parakeet_available,
    parakeet_favors_names,
    resolve_provider,
)
from churchclips.web.app import templates
from churchclips.web.jobs import Job, step
from churchclips.web.routes.common import settings_of

router = APIRouter()
NAMES = {
    "parakeet": "Parakeet",
    "faster_whisper": "Whisper",
    "mlx_whisper": "Whisper (MLX)",
}


def speech_label(settings: TranscribeSettings) -> str:
    return NAMES[resolve_provider(settings)]


def _downloaded(settings: TranscribeSettings, provider: str) -> bool:
    """Is this engine's model on this computer? (False when it can't run here.)"""
    try:
        transcriber = get_transcriber(settings.model_copy(update={"provider": provider}))
    except TranscriptionError:
        return False
    needs_download = getattr(transcriber, "needs_download", None)
    return needs_download is None or not needs_download()


def _page(request: Request, message: str | None = None, error: str | None = None) -> HTMLResponse:
    s = settings_of(request)
    shown = ["parakeet", "faster_whisper"] if parakeet_available() else ["faster_whisper"]
    jobs = request.app.state.jobs
    return templates.TemplateResponse(
        request,
        "speech.html",
        {
            "s": s,
            "chosen": resolve_provider(s.transcribe),
            "label": speech_label(s.transcribe),
            "parakeet": parakeet_available(),
            "favors_names": parakeet_favors_names(),
            "parakeet_gb": 2.5 if parakeet_favors_names() else 0.7,
            "english": s.transcribe.language == "en",
            "downloaded": {p: _downloaded(s.transcribe, p) for p in shown},
            "jobs": {p: jobs.find("speech", p) for p in shown},
            "message": message,
            "error": error,
        },
    )


@router.get("/settings/speech", response_class=HTMLResponse)
def speech_page(request: Request) -> HTMLResponse:
    return _page(request)


@router.post("/settings/speech", response_class=HTMLResponse)
def save_speech(
    request: Request, provider: str = Form(...), vocabulary: str = Form("")
) -> HTMLResponse:
    current = settings_of(request)
    names = [" ".join(line.split()) for line in vocabulary.replace(",", "\n").splitlines()]
    names = list(dict.fromkeys(n for n in names if n))
    path = settings_file(current)
    try:
        get_transcriber(current.transcribe.model_copy(update={"provider": provider}))
        updated = update_config(path, {"transcribe": {"provider": provider, "vocabulary": names}})
    except (SettingsError, TranscriptionError) as exc:
        return _page(request, error=f"Not saved: {str(exc).splitlines()[-1]}")
    request.app.state.settings = current.model_copy(
        update={"transcribe": updated.transcribe, "config_file": path}
    )
    return _page(request, message="Saved. Sermons you add from now on use this.")


@router.post("/settings/speech/download/{provider}", response_class=HTMLResponse)
def download(request: Request, provider: str) -> HTMLResponse:
    try:
        settings = settings_of(request).transcribe
        transcriber = get_transcriber(settings.model_copy(update={"provider": provider}))
        fetch = transcriber.download  # type: ignore[attr-defined]
    except (TranscriptionError, AttributeError) as exc:
        job = Job(0, "speech", provider, status="failed", message=str(exc))
        return templates.TemplateResponse(request, "partials/job.html", {"job": job})

    def work(job: Job) -> None:
        size = transcriber.download_gb  # type: ignore[attr-defined]
        step(job, f"Downloading {NAMES[provider]} ({size} GB)", 0.0, 1.0, 180)
        fetch()
        job.message = f"{NAMES[provider]} is on this computer."

    job = request.app.state.jobs.start("speech", provider, work)
    return templates.TemplateResponse(request, "partials/job.html", {"job": job})
