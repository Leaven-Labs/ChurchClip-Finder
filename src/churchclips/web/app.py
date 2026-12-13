"""The review page. Phase 1 binds to 127.0.0.1 by default and never publishes anything."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from churchclips import __version__
from churchclips.core.settings import Settings, load_settings

WEB_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=WEB_DIR / "templates")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else load_settings()
    app = FastAPI(title="ChurchClips Finder", version=__version__)
    app.state.settings = settings
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request, "index.html", {"version": __version__})

    @app.get("/partials/status", response_class=HTMLResponse)
    def status(request: Request) -> HTMLResponse:
        current: Settings = request.app.state.settings
        return templates.TemplateResponse(
            request,
            "partials/status.html",
            {
                "version": __version__,
                "provider": current.llm.provider,
                "database": current.paths.database_path,
            },
        )

    return app
