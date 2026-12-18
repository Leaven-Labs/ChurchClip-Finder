"""The Settings page: everyday options a media team adjusts, saved to the config file."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from churchclips.core.config_file import settings_file, update_config
from churchclips.core.settings import SettingsError
from churchclips.web.app import templates
from churchclips.web.routes.common import learning_of, settings_of
from churchclips.web.routes.looks import looks_context

router = APIRouter()


def _page(request: Request, message: str | None = None, error: str | None = None) -> HTMLResponse:
    from churchclips.web.model_status import status
    from churchclips.web.routes.speech import speech_label

    current = settings_of(request)
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "status": status(settings_of(request)),
            "s": current,
            "learning": learning_of(current),
            "speech": speech_label(current.transcribe),
            "path": settings_file(current),
            "message": message,
            "error": error,
            **looks_context(request),
        },
    )


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request) -> HTMLResponse:
    return _page(request)


@router.post("/settings", response_class=HTMLResponse)
def save_settings(
    request: Request,
    min_seconds: float = Form(...),
    target_seconds: float = Form(...),
    max_seconds: float = Form(...),
    learn_from_decisions: bool = Form(False),
    v_captions: bool = Form(False),
    v_title: bool = Form(False),
    v_title_seconds: float = Form(3.0),
    v_end_card: bool = Form(False),
    v_end_card_seconds: float = Form(3.0),
    v_end_card_line1: str = Form("Watch the full message"),
    v_end_card_line2: str = Form(""),
    v_normalize_loudness: bool = Form(False),
    v_follow_preacher: bool = Form(False),
    updates_check: bool = Form(False),
) -> HTMLResponse:
    current = settings_of(request)
    path = settings_file(current)
    try:
        updated = update_config(
            path,
            {
                "clips": {
                    "min_seconds": min_seconds,
                    "target_seconds": target_seconds,
                    "max_seconds": max_seconds,
                },
                "finder": {"learn_from_decisions": learn_from_decisions},
                "vertical": {
                    "captions": v_captions,
                    "title": v_title,
                    "title_seconds": v_title_seconds,
                    "end_card": v_end_card,
                    "end_card_seconds": v_end_card_seconds,
                    "end_card_line1": " ".join(v_end_card_line1.split()),
                    "end_card_line2": " ".join(v_end_card_line2.split()),
                    "normalize_loudness": v_normalize_loudness,
                    "follow_preacher": v_follow_preacher,
                },
                "updates": {"check": updates_check},
            },
        )
    except SettingsError as exc:
        detail = str(exc).splitlines()
        reason = next((line.strip() for line in detail if "Value error" in line), detail[-1])
        return _page(request, error=f"Not saved: {reason.removeprefix('Value error, ')}")
    # Keep the running app's paths; take the new everyday settings.
    request.app.state.settings = current.model_copy(
        update={
            "clips": updated.clips,
            "finder": updated.finder,
            "vertical": updated.vertical,
            "updates": updated.updates,
            "config_file": path,
        }
    )
    return _page(
        request,
        message="Saved. New finder runs use these settings; clips found before keep "
        "their checks until you nudge them.",
    )
