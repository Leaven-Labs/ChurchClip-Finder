"""Connecting a YouTube channel, and sending a video to it once a person confirms.

Nothing here sends on its own: the review shows exactly what will go out, and only
confirming that review adds it to the queue. Connecting and sending work only from the
computer the app runs on, because ``churchclips serve`` can be opened to a network and has
no sign-in of its own.
"""

from __future__ import annotations

import contextlib
import ipaddress
import itertools
import logging
import threading
import webbrowser
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from churchclips.core.config_file import settings_file, update_config
from churchclips.core.models import CandidateRow, Sermon, UploadRow
from churchclips.core.settings import SettingsError
from churchclips.vertical.service import made_file
from churchclips.web.app import LOCAL_HOSTS, hostname, templates
from churchclips.web.jobs import Job
from churchclips.web.routes.common import not_found, session_for, settings_of
from churchclips.youtube.api import YouTubeError
from churchclips.youtube.auth import Access, SignIn, channel
from churchclips.youtube.connection import (
    CHECK_AFTER,
    KEEP_WITHOUT_ACCESS,
    NOT_AGREED,
    TERMS,
    end_access,
    forget_uploads,
    has_agreed,
    refresh_uploads,
)
from churchclips.youtube.service import (
    ACTIVE,
    ANOTHER_COPY,
    BUSY,
    MAX_DESCRIPTION,
    MAX_THUMBNAIL,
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
    keep_thumbnail,
    read_details,
    sermon_item,
    thumbnail_file,
)
from churchclips.youtube.upload import Details
from churchclips.youtube.vault import CLIENT_SECRET, REFRESH_TOKEN, VaultError

log = logging.getLogger(__name__)
router = APIRouter()
AGREE_FIRST = "Read the privacy policy and terms, then tick the box to agree."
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
            "agreed": has_agreed(settings_of(request)),
            "where": request.app.state.vault.where(),
            "here": is_here(request),
            "elsewhere": ELSEWHERE,
            "message": message,
            "error": error,
        },
    )


def _save(app: FastAPI, **values: Any) -> None:
    """Save YouTube settings in the config file and the running app."""
    path = settings_file(app.state.settings)
    update_config(path, {"youtube": values})
    now = app.state.settings
    app.state.settings = now.model_copy(
        update={"youtube": now.youtube.model_copy(update=values), "config_file": path}
    )


def _forget(app: FastAPI) -> None:
    """Delete the sign-in and everything YouTube told the app."""
    app.state.vault.remove(REFRESH_TOKEN)
    app.state.vault.remove(CLIENT_SECRET)
    with app.state.sessions() as session:
        forget_uploads(session)
    app.state.results.forget()
    _save(app, channel_id="", channel_title="", checked="")


def check_sign_in(app: FastAPI, today: date) -> None:
    """See that the channel's owner still allows the app, about once a week, and ask
    again about the videos that were sent. YouTube's data is deleted when the sign-in ended
    and hadn't worked for 30 days. No connection proves nothing, so it changes nothing."""
    state, youtube = app.state, app.state.settings.youtube
    if not youtube.channel_id or not state.sender.alone():
        return
    try:
        last = date.fromisoformat(youtube.checked)
    except ValueError:
        last = None
    if last is not None and today - last < CHECK_AFTER:
        return
    try:
        with state.youtube_http() as http:
            access = Access(http, youtube.client_id, state.vault)
            found = channel(http, access.token())
            title = found.title if found.id == youtube.channel_id else youtube.channel_title
            with state.sessions() as session:
                refresh_uploads(session, http, access, youtube.channel_id, today)
    except YouTubeError as exc:
        if exc.reason != "invalid_grant":
            return
        if state.settings.youtube != youtube:  # connected again meanwhile
            return
        if last is not None:
            if today - last >= KEEP_WITHOUT_ACCESS and not state.sender.busy():
                _forget(app)
            return
        title = youtube.channel_title  # start counting the 30 days from now
    if state.settings.youtube == youtube:
        _save(app, checked=today.isoformat(), channel_title=title)


def check_sign_in_in_background(app: FastAPI) -> None:
    """Without holding up the app (the app and ``churchclips serve`` call this)."""

    def run() -> None:
        try:
            check_sign_in(app, date.today())
        except Exception as exc:  # tried again at the next start
            log.warning("Checking the YouTube sign-in failed: %s", type(exc).__name__)

    threading.Thread(target=run, daemon=True, name="youtube-check").start()


@router.get("/settings/youtube", response_class=HTMLResponse)
def youtube_page(request: Request) -> HTMLResponse:
    return _page(request)


@router.post("/settings/youtube/connect", response_class=HTMLResponse, dependencies=HERE)
def connect(
    request: Request,
    client_id: str = Form(""),
    client_secret: str = Form(""),
    agree: str = Form(""),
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
    if agree != "yes":
        return refuse(AGREE_FIRST)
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
            _save(
                request.app,
                client_id=client_id,
                channel_id=found.id,
                channel_title=found.title,
                agreed=TERMS,
                checked=date.today().isoformat(),
            )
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
    """End the app's access at Google, then delete the sign-in and what YouTube told the
    app. If Google can't be told, nothing changes, so it can be tried again."""
    state = request.app.state
    if not state.sender.alone():
        return _page(request, error=ANOTHER_COPY)
    if state.sender.busy():
        return _page(request, error=BUSY)
    try:
        token = state.vault.get(REFRESH_TOKEN)
        if token:
            with state.youtube_http() as http:
                end_access(http, token)
    except (VaultError, YouTubeError) as exc:
        return _page(request, error=f"{exc} Nothing was disconnected.")
    try:
        _forget(request.app)
    except (VaultError, SettingsError, OSError) as exc:
        return _page(request, error=str(exc) or "That couldn't be saved.")
    return _page(request, message="Disconnected. The sign-in and YouTube's data were deleted here.")


@router.post("/settings/youtube/agree", response_class=HTMLResponse, dependencies=HERE)
def agree_again(request: Request, agree: str = Form("")) -> HTMLResponse:
    """Agree to changed terms without connecting again."""
    if agree != "yes":
        return _page(request, error=AGREE_FIRST)
    try:
        _save(request.app, agreed=TERMS)
    except (SettingsError, OSError):
        return _page(request, error="The settings file couldn't be saved.")
    return _page(request, message="Thank you. That's saved.")


@router.get("/privacy", response_class=HTMLResponse)
def privacy(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "privacy.html", {"date": date.fromisoformat(TERMS)})


@router.post("/settings/youtube/description", response_class=HTMLResponse, dependencies=HERE)
def save_description(request: Request, description: str = Form("")) -> HTMLResponse:
    text = description.replace("\r\n", "\n").strip()
    if len(text) > MAX_DESCRIPTION or set("<>") & set(text):
        return _page(
            request,
            error="Not saved: a description can be at most 5,000 characters, without < or >.",
        )
    try:
        _save(request.app, description=text)
    except (SettingsError, OSError):
        return _page(request, error="The settings file couldn't be saved.")
    return _page(request, message="Saved. New videos start with this description.")


# --- what can be sent ----------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    """A clip or a full sermon, and where its form lives on the page."""

    kind: str
    """clips or sermons, as in the address."""
    id: int

    @property
    def url(self) -> str:
        return f"/youtube/{self.kind}/{self.id}"

    @property
    def box(self) -> str:
        return f"ytbox-{self.id}" if self.kind == "clips" else f"ytbox-sermon-{self.id}"


def target(kind: Literal["clips", "sermons"], target_id: int) -> Target:
    return Target(kind, target_id)


TARGET = Depends(target)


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


def latest_of_sermon(session: Session, sermon_id: int) -> UploadRow | None:
    found = select(UploadRow).where(UploadRow.kind == "sermon", UploadRow.sermon_id == sermon_id)
    return session.scalars(found.order_by(UploadRow.id.desc()).limit(1)).first()


def sermon_strip(request: Request, session: Session, sermon: Sermon) -> dict[str, Any]:
    """What the full sermon's card says about YouTube: whether it can be sent now."""
    why = ""
    row = latest_of_sermon(session, sermon.id)
    try:
        sermon_item(session, sermon.id, settings_of(request))
    except SendError as exc:
        why = str(exc)
    if row is not None and row.status in ACTIVE:
        state = "active"
    elif why:
        state = "refused"
    elif not settings_of(request).youtube.channel_id:
        state = "unconnected"
    else:
        state = "ready" if is_here(request) else "elsewhere"
    return {"state": state, "id": sermon.id, "why": why, "long": is_long(sermon)}


def is_long(sermon: Sermon) -> bool:
    return (sermon.duration_seconds or 0) > 15 * 60


def upload_context(request: Request, row: UploadRow) -> dict[str, Any]:
    sender = request.app.state.sender
    return {
        "u": row,
        "active": row.status in ACTIVE,
        "share": sender.sent_share(row.id),
        "here": is_here(request),
        "can_cancel": sender.can_cancel(row.id) and is_here(request),
    }


def sermon_card(request: Request, session: Session, sermon: Sermon) -> dict[str, Any]:
    row = latest_of_sermon(session, sermon.id)
    return {
        "strip": sermon_strip(request, session, sermon),
        "upload": upload_context(request, row) if row else None,
    }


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


@router.get("/youtube/thumbnails/{name}")
def thumbnail(request: Request, name: str) -> FileResponse:
    """A chosen thumbnail, for the form and the review."""
    try:
        return FileResponse(thumbnail_file(name, settings_of(request)))
    except SendError:
        raise not_found("Thumbnail") from None


@router.get("/youtube/{kind}/{target_id}", response_class=HTMLResponse)
def strip(request: Request, t: Target = TARGET) -> HTMLResponse:
    with session_for(request) as session:
        if t.kind == "sermons":
            sermon = session.get(Sermon, t.id)
            if sermon is None:
                raise not_found("Sermon")
            context = sermon_strip(request, session, sermon)
            return templates.TemplateResponse(
                request, "partials/youtube_sermon.html", {"y": context}
            )
        c = session.get(CandidateRow, t.id)
        if c is None:
            raise not_found("Clip")
        done, changed = made_file(session, c, settings_of(request))
        context = clip_strip(request, session, c, done is not None, changed)
        return templates.TemplateResponse(request, "partials/youtube_clip.html", {"y": context})


@router.get("/youtube/{kind}/{target_id}/box", response_class=HTMLResponse)
def box(request: Request, t: Target = TARGET) -> HTMLResponse:
    """What the box shows without a form in it: the last upload, if there was one."""
    with session_for(request) as session:
        row = latest(session, t.id) if t.kind == "clips" else latest_of_sermon(session, t.id)
        if row is None:
            return HTMLResponse("")
        return templates.TemplateResponse(
            request, "partials/youtube_status.html", upload_context(request, row)
        )


def _form(
    request: Request, t: Target, values: Mapping[str, str], error: str | None = None
) -> HTMLResponse:
    context = {
        "t": t,
        "channel": settings_of(request).youtube.channel_title,
        "f": values,
        "error": error,
        "today": datetime.now().astimezone().date().isoformat(),
        "zone": datetime.now().astimezone().tzname() or "this computer's time",
    }
    return templates.TemplateResponse(request, "partials/youtube_form.html", context)


def _refused(request: Request, why: str) -> HTMLResponse:
    return templates.TemplateResponse(request, "partials/youtube_refused.html", {"why": why})


def _item(request: Request, session: Session, t: Target) -> Item:
    """The clip or sermon as it could be sent now."""
    if not has_agreed(settings_of(request)):
        raise SendError(NOT_AGREED)
    if t.kind == "sermons":
        try:
            return sermon_item(session, t.id, settings_of(request))
        except LookupError:
            raise not_found("Sermon") from None
    c = session.get(CandidateRow, t.id)
    if c is None:
        raise not_found("Clip")
    for key in (str(t.id), f"sermon-{c.run.sermon_id}"):
        job = request.app.state.jobs.find("vertical", key)
        if job is not None and job.status == "running":
            raise SendError("Wait until the clip is made, then send it.")
    return clip_item(session, t.id, settings_of(request))


@router.get("/youtube/{kind}/{target_id}/form", response_class=HTMLResponse, dependencies=HERE)
def form(request: Request, t: Target = TARGET) -> HTMLResponse:
    with session_for(request) as session:
        try:
            _item(request, session, t)
        except SendError as exc:
            return _refused(request, str(exc))
        if t.kind == "sermons":
            sermon = session.get(Sermon, t.id)
            title = sermon.title if sermon else ""
        else:
            c = session.get(CandidateRow, t.id)
            title = (c.title if c.title_override is None else c.title_override) if c else ""
        youtube = settings_of(request).youtube
        kids = {True: "yes", False: "no", None: ""}[youtube.made_for_kids]
        tomorrow = datetime.now().astimezone().date() + timedelta(days=1)
        values = {
            "title": title,
            "description": youtube.description,
            "visibility": "private",
            "kids": kids,
            "date": tomorrow.isoformat(),
            "time": "12:00",
        }
        return _form(request, t, values)


def _review(
    request: Request,
    session: Session,
    t: Target,
    item: Item,
    d: Details,
    values: Mapping[str, str],
    notice: str | None = None,
) -> HTMLResponse:
    """Exactly what will go out, with the mark that confirming sends back."""
    youtube = settings_of(request).youtube
    sermon = session.get(Sermon, item.sermon_id)
    context = {
        "t": t,
        "item": item,
        "length": sermon.duration_seconds if sermon else None,
        "d": d,
        "f": values,
        "channel": youtube.channel_title,
        "mark": confirm_mark(item, d, youtube.channel_id, values.get("thumbnail", "")),
        "before": earlier(session, item),
        "notice": notice,
    }
    return templates.TemplateResponse(request, "partials/youtube_review.html", context)


async def typed(request: Request) -> dict[str, str]:
    """What was typed. A new thumbnail is kept under a name, which takes its place; what is
    wrong with one is in ``bad_thumbnail``. Only a full sermon has a thumbnail."""
    form = await request.form()
    values = {k: v for k, v in form.items() if isinstance(v, str)}
    values.pop("bad_thumbnail", None)
    if request.path_params.get("kind") != "sermons" or values.get("no_thumbnail"):
        values["thumbnail"] = ""
    picture = form.get("picture")
    try:
        if values.get("thumbnail"):
            thumbnail_file(values["thumbnail"], settings_of(request))
        sermon = request.path_params.get("kind") == "sermons"
        if sermon and isinstance(picture, UploadFile) and picture.filename:
            data = await picture.read(MAX_THUMBNAIL + 1)
            values["thumbnail"] = keep_thumbnail(data, settings_of(request))
    except SendError as exc:
        values["thumbnail"], values["bad_thumbnail"] = "", str(exc)
    return values


def _details(values: Mapping[str, str]) -> Details:
    if why := values.get("bad_thumbnail"):
        raise SendError(why)
    return read_details(values, datetime.now(UTC))


@router.post("/youtube/{kind}/{target_id}/review", response_class=HTMLResponse, dependencies=HERE)
def review(
    request: Request,
    t: Target = TARGET,
    values: dict[str, str] = Depends(typed),  # noqa: B008
) -> HTMLResponse:
    """Check what was typed and show what will happen. Sends nothing."""
    with session_for(request) as session:
        try:
            item = _item(request, session, t)
        except SendError as exc:
            return _refused(request, str(exc))
        if values.get("back"):
            return _form(request, t, values)
        try:
            d = _details(values)
        except SendError as exc:
            return _form(request, t, values, str(exc))
        return _review(request, session, t, item, d, values)


@router.post("/youtube/{kind}/{target_id}/send", response_class=HTMLResponse, dependencies=HERE)
def send(
    request: Request,
    t: Target = TARGET,
    values: dict[str, str] = Depends(typed),  # noqa: B008
) -> HTMLResponse:
    """The person confirmed a review: send it, if everything is still as they saw it."""
    with session_for(request) as session:
        try:
            item = _item(request, session, t)
        except SendError as exc:
            return _refused(request, str(exc))
        try:
            d = _details(values)
        except SendError as exc:
            return _form(request, t, values, str(exc))
        if not request.app.state.sender.alone():
            return _refused(request, ANOTHER_COPY)
        again = values.get("again") == "yes"
        try:
            row = add(
                session,
                item,
                d,
                settings_of(request),
                values.get("mark", ""),
                again,
                values.get("thumbnail", ""),
            )
        except SendError as exc:
            if str(exc) in (NOT_REVIEWED, SENT_BEFORE):
                return _review(request, session, t, item, d, values, str(exc))
            return _refused(request, str(exc))
        request.app.state.sender.put(row.id)
        if d.made_for_kids != settings_of(request).youtube.made_for_kids:
            with contextlib.suppress(SettingsError, OSError):  # only a convenience
                _save(request.app, made_for_kids=d.made_for_kids)
        response = templates.TemplateResponse(
            request, "partials/youtube_status.html", upload_context(request, row)
        )
        response.headers["HX-Trigger"] = "clipfile"
        return response
