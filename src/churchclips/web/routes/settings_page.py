"""The Settings page: everyday options a media team adjusts, saved to the config file."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from churchclips.core.config_file import settings_file, update_config
from churchclips.core.settings import SettingsError
from churchclips.web.app import templates
from churchclips.web.routes.common import settings_of

router = APIRouter()


def _page(request: Request, message: str | None = None, error: str | None = None) -> HTMLResponse:
    current = settings_of(request)
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "s": current,
            "path": settings_file(current),
            "message": message,
            "error": error,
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
            },
        )
    except SettingsError as exc:
        detail = str(exc).splitlines()
        reason = next((line.strip() for line in detail if "Value error" in line), detail[-1])
        return _page(request, error=f"Not saved: {reason.removeprefix('Value error, ')}")
    # Keep the running app's paths; take the new everyday settings.
    request.app.state.settings = current.model_copy(
        update={"clips": updated.clips, "finder": updated.finder, "config_file": path}
    )
    return _page(
        request,
        message="Saved. New finder runs use these settings; clips found before keep "
        "their checks until you nudge them.",
    )
