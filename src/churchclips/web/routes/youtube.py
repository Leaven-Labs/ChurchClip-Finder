"""Connecting a YouTube channel, and sending a clip to it once a person confirms.

Nothing here sends on its own: the review shows exactly what will go out, and only
confirming that review adds it to the queue. Connecting and sending work only from the
computer the app runs on, because ``churchclips serve`` can be opened to a network and has
no sign-in of its own.
"""

from __future__ import annotations

import contextlib
import ipaddress
import itertools
import webbrowser
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from churchclips.core.config_file import settings_file, update_config
from churchclips.core.models import CandidateRow, UploadRow
from churchclips.core.settings import SettingsError
from churchclips.vertical.service import made_file
from churchclips.web.app import LOCAL_HOSTS, hostname, templates
from churchclips.web.jobs import Job
from churchclips.web.routes.common import not_found, session_for, settings_of
from churchclips.youtube.api import YouTubeError
from churchclips.youtube.auth import SignIn, channel
from churchclips.youtube.service import (
    ACTIVE,
    ANOTHER_COPY,
    BUSY,
    MAX_DESCRIPTION,
    NOT_REVIEWED,
    SENT_BEFORE,
    Item,
    SendError,
    active,
    add,
    clip_item,
    confirm_mark,
    earlier,
    in_utc,
    read_details,
)
from churchclips.youtube.upload import Details
from churchclips.youtube.vault import CLIENT_SECRET, REFRESH_TOKEN, VaultError

router = APIRouter()
ELSEWHERE = "Do this on the computer that runs ChurchClips Finder."
CLIENT_ENDING = ".apps.googleusercontent.com"
_attempts = itertools.count(1)


def is_here(request: Request) -> bool:
    """Whether the page is open on the computer the app runs on, under that computer's own
    name: another name that leads here could be a web page's trick (DNS rebinding)."""
    if hostname(request.headers.get("host", "")) not in LOCAL_HOSTS:
        return False
    try:
        address = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return (mapped or address).is_loopback


def only_here(request: Request) -> None:
    if not is_here(request):
        raise HTTPException(403, ELSEWHERE)


HERE = [Depends(only_here)]


def said_time(when: datetime | None) -> str:
    """A time for people, in this computer's zone: Tuesday, January 5, 2027 at 12:00 PM CST."""
    when = in_utc(when)
    if when is None:
        return ""
    t = when.astimezone()
    clock = f"{t.hour % 12 or 12}:{t:%M} {'AM' if t.hour < 12 else 'PM'}"
    return f"{t:%A}, {t:%B} {t.day}, {t.year} at {clock} {t.tzname() or ''}".rstrip()


def _passed(when: datetime | None) -> bool:
    when = in_utc(when)
    return when is not None and when <= datetime.now(UTC)


templates.env.filters["said_time"] = said_time
templates.env.filters["passed"] = _passed


# --- connecting ---------------------------------------------------------------------------


def _page(request: Request, message: str | None = None, error: str | None = None) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "youtube.html",
        {
            "youtube": settings_of(request).youtube,
            "where": request.app.state.vault.where(),
            "here": is_here(request),
            "elsewhere": ELSEWHERE,
            "message": message,
            "error": error,
        },
    )


def _save(request: Request, **values: Any) -> None:
    """Save YouTube settings in the config file and the running app."""
    current = settings_of(request)
    path = settings_file(current)
    update_config(path, {"youtube": values})
    now = settings_of(request)
    request.app.state.settings = now.model_copy(
        update={"youtube": now.youtube.model_copy(update=values), "config_file": path}
    )


@router.get("/settings/youtube", response_class=HTMLResponse)
def youtube_page(request: Request) -> HTMLResponse:
    return _page(request)


@router.post("/settings/youtube/connect", response_class=HTMLResponse, dependencies=HERE)
def connect(
    request: Request, client_id: str = Form(""), client_secret: str = Form("")
) -> HTMLResponse:
    """Open Google's sign-in in this computer's browser and wait for the answer in a job.
    The connection there was stays until the new one has worked."""
    state = request.app.state
    vault = state.vault
    client_id, client_secret = client_id.strip(), client_secret.strip()

    def refuse(why: str) -> HTMLResponse:
        return templates.TemplateResponse(
            request, "partials/youtube_connecting.html", {"error": why}
        )

    if not state.sender.alone():
        return refuse(ANOTHER_COPY)
    if state.sender.busy():
        return refuse(BUSY)
    if not client_id.endswith(CLIENT_ENDING):
        return refuse(f"The client ID should end with {CLIENT_ENDING}")
    if why := vault.available():
        return refuse(why)
    try:
        if not client_secret and client_id == settings_of(request).youtube.client_id:
            client_secret = vault.get(CLIENT_SECRET) or ""
    except VaultError as exc:
        return refuse(str(exc))
    if not client_secret:
        return refuse("Paste the client secret.")

    before = getattr(state, "youtube_signin", None)
    if before is not None:
        before.cancel()
    signin = SignIn(client_id, client_secret)
    try:
        address = signin.start()
    except OSError:
        return refuse("The sign-in couldn't start on this computer. Try again.")
    state.youtube_signin = signin

    def work(job: Job) -> None:
        job.message = "Waiting for you in the browser"
        with state.youtube_http() as http:
            tokens = signin.wait(http)
            found = channel(http, tokens.access_token)
        if state.sender.busy():  # started while the person was signing in
            raise YouTubeError(BUSY)
        kept = {name: vault.get(name) for name in (CLIENT_SECRET, REFRESH_TOKEN)}
        try:
            vault.set(CLIENT_SECRET, client_secret)
            vault.set(REFRESH_TOKEN, tokens.refresh_token)
            _save(request, client_id=client_id, channel_id=found.id, channel_title=found.title)
        except (VaultError, SettingsError, OSError) as exc:
            for name, value in kept.items():  # back to the connection there was
                with contextlib.suppress(VaultError):
                    vault.set(name, value) if value else vault.remove(name)
            if isinstance(exc, VaultError):
                raise
            raise YouTubeError("The settings file couldn't be saved. Nothing changed.") from None
        job.message = f"Connected to {found.title}."
        job.link, job.link_label = "/settings/youtube", "Continue"

    job = state.jobs.start("youtube", f"connect-{next(_attempts)}", work)
    webbrowser.open(address)
    return templates.TemplateResponse(
        request, "partials/youtube_connecting.html", {"job": job, "address": address}
    )


@router.post("/settings/youtube/disconnect", response_class=HTMLResponse, dependencies=HERE)
def disconnect(request: Request) -> HTMLResponse:
    """Forget the sign-in on this computer. Google isn't asked to end it: that ends it for
    the whole Google project, which another app (Stream Scheduler) may be using."""
    if not request.app.state.sender.alone():
        return _page(request, error=ANOTHER_COPY)
    if request.app.state.sender.busy():
        return _page(request, error=BUSY)
    try:
        request.app.state.vault.remove(REFRESH_TOKEN)
        request.app.state.vault.remove(CLIENT_SECRET)
        _save(request, channel_id="", channel_title="")
    except (VaultError, SettingsError, OSError) as exc:
        return _page(request, error=str(exc) or "That couldn't be saved.")
    return _page(request, message="Disconnected. The sign-in was removed from this computer.")


@router.post("/settings/youtube/description", response_class=HTMLResponse, dependencies=HERE)
def save_description(request: Request, description: str = Form("")) -> HTMLResponse:
    text = description.replace("\r\n", "\n").strip()
    if len(text) > MAX_DESCRIPTION or set("<>") & set(text):
        return _page(
            request,
            error="Not saved: a description can be at most 5,000 characters, without < or >.",
        )
    try:
        _save(request, description=text)
    except (SettingsError, OSError):
        return _page(request, error="The settings file couldn't be saved.")
    return _page(request, message="Saved. New videos start with this description.")


# --- a clip -------------------------------------------------------------------------------


def clip_strip(
    request: Request, session: Session, c: CandidateRow, done: bool, changed: bool
) -> dict[str, Any]:
    """What the clip's card says about YouTube: whether it can be sent now."""
    if not done:
        state = "unmade"
    elif not settings_of(request).youtube.channel_id:
        state = "unconnected"
    elif active(session, candidate_id=c.id):
        state = "active"
    elif changed:
        state = "changed"
    else:
        state = "ready" if is_here(request) else "elsewhere"
    return {"state": state, "id": c.id}


def latest(session: Session, candidate_id: int) -> UploadRow | None:
    found = select(UploadRow).where(UploadRow.candidate_id == candidate_id)
    return session.scalars(found.order_by(UploadRow.id.desc()).limit(1)).first()


def upload_context(request: Request, row: UploadRow) -> dict[str, Any]:
    sender = request.app.state.sender
    return {
        "u": row,
        "active": row.status in ACTIVE,
        "share": sender.sent_share(row.id),
        "can_cancel": sender.can_cancel(row.id) and is_here(request),
    }


@router.get("/youtube/clips/{candidate_id}", response_class=HTMLResponse)
def strip(request: Request, candidate_id: int) -> HTMLResponse:
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Clip")
        done, changed = made_file(session, c, settings_of(request))
        context = clip_strip(request, session, c, done is not None, changed)
        return templates.TemplateResponse(request, "partials/youtube_clip.html", {"y": context})


@router.get("/youtube/clips/{candidate_id}/box", response_class=HTMLResponse)
def box(request: Request, candidate_id: int) -> HTMLResponse:
    """What the box shows without a form in it: the last upload, if there was one."""
    with session_for(request) as session:
        row = latest(session, candidate_id)
        if row is None:
            return HTMLResponse("")
        return templates.TemplateResponse(
            request, "partials/youtube_status.html", upload_context(request, row)
        )


def _form(
    request: Request, candidate_id: int, values: Mapping[str, str], error: str | None = None
) -> HTMLResponse:
    context = {
        "id": candidate_id,
        "channel": settings_of(request).youtube.channel_title,
        "f": values,
        "error": error,
        "today": datetime.now().astimezone().date().isoformat(),
        "zone": datetime.now().astimezone().tzname() or "this computer's time",
    }
    return templates.TemplateResponse(request, "partials/youtube_form.html", context)


def _refused(request: Request, why: str) -> HTMLResponse:
    return templates.TemplateResponse(request, "partials/youtube_refused.html", {"why": why})


def _item(request: Request, session: Session, candidate_id: int) -> Item:
    """The clip as it could be sent now."""
    c = session.get(CandidateRow, candidate_id)
    if c is None:
        raise not_found("Clip")
    for key in (str(candidate_id), f"sermon-{c.run.sermon_id}"):
        job = request.app.state.jobs.find("vertical", key)
        if job is not None and job.status == "running":
            raise SendError("Wait until the clip is made, then send it.")
    return clip_item(session, candidate_id, settings_of(request))


@router.get("/youtube/clips/{candidate_id}/form", response_class=HTMLResponse)
def form(request: Request, candidate_id: int) -> HTMLResponse:
    with session_for(request) as session:
        try:
            _item(request, session, candidate_id)
        except SendError as exc:
            return _refused(request, str(exc))
        c = session.get(CandidateRow, candidate_id)
        assert c is not None
        youtube = settings_of(request).youtube
        kids = {True: "yes", False: "no", None: ""}[youtube.made_for_kids]
        tomorrow = datetime.now().astimezone().date() + timedelta(days=1)
        values = {
            "title": c.title_override if c.title_override is not None else c.title,
            "description": youtube.description,
            "visibility": "private",
            "kids": kids,
            "date": tomorrow.isoformat(),
            "time": "12:00",
        }
        return _form(request, candidate_id, values)


def _review(
    request: Request,
    session: Session,
    item: Item,
    d: Details,
    values: Mapping[str, str],
    notice: str | None = None,
) -> HTMLResponse:
    """Exactly what will go out, with the mark that confirming sends back."""
    youtube = settings_of(request).youtube
    context = {
        "id": item.candidate_id,
        "d": d,
        "f": values,
        "channel": youtube.channel_title,
        "mark": confirm_mark(item, d, youtube.channel_id),
        "before": earlier(session, item),
        "notice": notice,
    }
    return templates.TemplateResponse(request, "partials/youtube_review.html", context)


async def typed(request: Request) -> dict[str, str]:
    return {k: v for k, v in (await request.form()).items() if isinstance(v, str)}


@router.post("/youtube/clips/{candidate_id}/review", response_class=HTMLResponse, dependencies=HERE)
def review(
    request: Request,
    candidate_id: int,
    values: dict[str, str] = Depends(typed),  # noqa: B008
) -> HTMLResponse:
    """Check what was typed and show what will happen. Sends nothing."""
    with session_for(request) as session:
        try:
            item = _item(request, session, candidate_id)
        except SendError as exc:
            return _refused(request, str(exc))
        if values.get("back"):
            return _form(request, candidate_id, values)
        try:
            d = read_details(values, datetime.now(UTC))
        except SendError as exc:
            return _form(request, candidate_id, values, str(exc))
        return _review(request, session, item, d, values)


@router.post("/youtube/clips/{candidate_id}/send", response_class=HTMLResponse, dependencies=HERE)
def send(
    request: Request,
    candidate_id: int,
    values: dict[str, str] = Depends(typed),  # noqa: B008
) -> HTMLResponse:
    """The person confirmed a review: send it, if everything is still as they saw it."""
    with session_for(request) as session:
        try:
            item = _item(request, session, candidate_id)
        except SendError as exc:
            return _refused(request, str(exc))
        try:
            d = read_details(values, datetime.now(UTC))
        except SendError as exc:
            return _form(request, candidate_id, values, str(exc))
        if not request.app.state.sender.alone():
            return _refused(request, ANOTHER_COPY)
        again = values.get("again") == "yes"
        try:
            row = add(session, item, d, settings_of(request), values.get("mark", ""), again)
        except SendError as exc:
            if str(exc) in (NOT_REVIEWED, SENT_BEFORE):
                return _review(request, session, item, d, values, str(exc))
            return _refused(request, str(exc))
        request.app.state.sender.put(row.id)
        if d.made_for_kids != settings_of(request).youtube.made_for_kids:
            with contextlib.suppress(SettingsError, OSError):  # only a convenience
                _save(request, made_for_kids=d.made_for_kids)
        response = templates.TemplateResponse(
            request, "partials/youtube_status.html", upload_context(request, row)
        )
        response.headers["HX-Trigger"] = "clipfile"
        return response


def _status(request: Request, upload_id: int) -> HTMLResponse:
    with session_for(request) as session:
        row = session.get(UploadRow, upload_id)
        if row is None:
            raise not_found("Upload")
        response = templates.TemplateResponse(
            request, "partials/youtube_status.html", upload_context(request, row)
        )
        if row.status not in ACTIVE:
            response.headers["HX-Trigger"] = "clipfile"  # it can be sent again
        return response


@router.get("/youtube/uploads/{upload_id}", response_class=HTMLResponse)
def upload_status(request: Request, upload_id: int) -> HTMLResponse:
    return _status(request, upload_id)


@router.post("/youtube/uploads/{upload_id}/cancel", response_class=HTMLResponse, dependencies=HERE)
def cancel(request: Request, upload_id: int) -> HTMLResponse:
    request.app.state.sender.cancel(upload_id)
    return _status(request, upload_id)
