"""The review page. Binds to 127.0.0.1 by default. Nothing is sent to YouTube until a
person confirms that one video."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context

from churchclips import __version__
from churchclips.core.database import make_engine, make_session_factory, upgrade_database
from churchclips.core.settings import Settings, load_settings
from churchclips.review.service import ClipGone
from churchclips.segment import format_timecode
from churchclips.vertical import fonts
from churchclips.web.jobs import Jobs, running_for, scene, shown_progress
from churchclips.youtube.only_one import OnlyOne
from churchclips.youtube.results import Results
from churchclips.youtube.sender import Sender
from churchclips.youtube.vault import Vault

WEB_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=WEB_DIR / "templates")
templates.env.filters["tc"] = lambda s: format_timecode(s) if s is not None else "–"  # noqa: RUF001


@pass_context
def _church_line(context) -> str:  # type: ignore[no-untyped-def]
    """The church or channel name from Settings (the end card's second line)."""
    request = context.get("request")
    settings = getattr(getattr(request, "app", None), "state", None)
    settings = getattr(settings, "settings", None)
    return settings.vertical.end_card_line2 if settings else ""


@pass_context
def _learning(context) -> dict[str, object]:  # type: ignore[no-untyped-def]
    """What the pages say about learning from decisions, from the app's saved settings."""
    from churchclips.web.routes.common import learning_of

    return learning_of(context["request"].app.state.settings)


templates.env.globals["learning_for"] = _learning
templates.env.globals["app_version"] = __version__
templates.env.globals["church_line"] = _church_line
templates.env.globals["running_for"] = running_for
templates.env.globals["scene_of"] = scene
templates.env.globals["shown_progress"] = shown_progress


@pass_context
def _update(context):  # type: ignore[no-untyped-def]
    """A newer version, if the background check found one."""
    request = context.get("request")
    state = getattr(getattr(request, "app", None), "state", None)
    return getattr(state, "update", None)


templates.env.globals["available_update"] = _update


def check_for_updates_in_background(app: FastAPI) -> None:
    """Ask GitHub for a newer version without holding up the app (the app and
    ``churchclips serve`` call this; tests never do)."""
    import threading

    from churchclips.updates import check

    def run() -> None:
        app.state.update = check(app.state.settings)

    threading.Thread(target=run, daemon=True, name="update-check").start()


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def hostname(value: str) -> str:
    return (urlsplit(f"//{value}").hostname or "").lower()


def allowed_hosts(settings: Settings) -> set[str] | None:
    """Hostnames the page answers to; None when bound to every interface."""
    host = settings.web.host
    if host in ("0.0.0.0", "::"):
        return None
    return LOCAL_HOSTS | {host.lower()}


def _youtube_http() -> httpx2.Client:
    return httpx2.Client(timeout=httpx2.Timeout(30.0, read=120.0, write=120.0))


def create_app(
    settings: Settings | None = None,
    *,
    vault: Vault | None = None,
    youtube_http: Callable[[], httpx2.Client] = _youtube_http,
) -> FastAPI:
    settings = settings if settings is not None else load_settings()
    upgrade_database(settings)
    app = FastAPI(title="ChurchClips Finder", version=__version__)
    app.state.settings = settings
    app.state.sessions = make_session_factory(make_engine(settings))
    app.state.jobs = Jobs()
    app.state.update = None
    app.state.vault = vault or Vault()
    app.state.youtube_http = youtube_http
    app.state.sender = Sender(
        app.state.sessions,
        lambda: app.state.settings,
        app.state.vault,
        youtube_http,
        OnlyOne(settings.paths.data_dir / "youtube.lock"),
    )
    app.state.results = Results(lambda: app.state.settings, app.state.vault, youtube_http)
    app.state.sender.alone()  # tidies up after an earlier run, unless another copy is open
    fonts.use_data_dir(settings.paths.data_dir)  # where the church's own fonts are kept
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
    hosts = allowed_hosts(settings)

    @app.middleware("http")
    async def local_only(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Refuse requests for another host name (DNS rebinding) and form posts sent by
        other web sites (cross-site requests)."""
        host = hostname(request.headers.get("host", ""))
        if hosts is not None and host not in hosts:
            return PlainTextResponse("Unknown host.", status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and hostname(urlsplit(origin).netloc) != host:
                return PlainTextResponse("Cross-site request refused.", status_code=403)
        return await call_next(request)

    @app.exception_handler(ClipGone)
    def removed_meanwhile(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": "Candidate not found"}, status_code=404)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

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

    from churchclips.web.routes import (
        actions,
        add,
        export,
        golden,
        looks,
        media,
        model_setup,
        own_clips,
        pages,
        reread,
        settings_page,
        speech,
        vertical,
        youtube,
        youtube_results,
    )

    for module in (
        add,
        pages,
        media,
        actions,
        own_clips,
        reread,
        export,
        golden,
        settings_page,
        looks,
        model_setup,
        speech,
        vertical,
        youtube_results,
        youtube,
    ):  # /sermons/new before /sermons/{id}, /youtube/results/… before /youtube/{kind}/{id}
        app.include_router(module.router)
    return app
