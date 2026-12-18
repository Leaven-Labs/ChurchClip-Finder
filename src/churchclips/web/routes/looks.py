"""The church's caption looks and fonts, on the Settings page."""

from __future__ import annotations

import io
import re
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from PIL import Image

from churchclips.core.config_file import settings_file, update_config
from churchclips.core.models import LookRow
from churchclips.vertical import draw, fonts
from churchclips.vertical.looks import (
    BUILT_IN,
    NAMES,
    LookError,
    clips_using_font,
    clips_using_look,
    default_look,
    rename_look,
    resolve,
)
from churchclips.web.routes.common import session_for, settings_of

router = APIRouter()
REF = re.compile(r"^(classic|bold|clean|boxed|warm|saved:[0-9]+)$")


def looks_context(request: Request) -> dict[str, Any]:
    """What the Caption look card shows."""
    settings = settings_of(request)
    with session_for(request) as session:
        _, note = default_look(settings, session)
        saved = [
            {
                "id": r.id,
                "name": r.name,
                "ref": f"saved:{r.id}",
                "used": clips_using_look(session, f"saved:{r.id}"),
            }
            for r in session.query(LookRow).order_by(LookRow.name)
        ]
        own = [
            {"key": f.key, "name": f.name, "used": clips_using_font(session, f.key)}
            for f in fonts.available()
            if f.key.startswith(fonts.OWN)
        ]
    return {
        "built_in": [{"ref": k, "name": NAMES[k]} for k in BUILT_IN],
        "saved_looks": saved,
        "own_fonts": own,
        "default_ref": settings.vertical.look,
        "default_note": note,
    }


def _page(request: Request, message: str | None = None, error: str | None = None) -> HTMLResponse:
    from churchclips.web.routes.settings_page import _page as settings_page

    return settings_page(request, message=message, error=error)


@router.post("/settings/looks/default", response_class=HTMLResponse)
def set_default(request: Request, look: str = Form(...)) -> HTMLResponse:
    if not REF.match(look):
        raise HTTPException(status_code=422, detail="Unknown look.")
    with session_for(request) as session:
        if resolve(look, session) is None:
            raise HTTPException(status_code=422, detail="That look was removed.")
    current = settings_of(request)
    path = settings_file(current)
    updated = update_config(path, {"vertical": {"look": look}})
    request.app.state.settings = current.model_copy(
        update={"vertical": updated.vertical, "config_file": path}
    )
    return _page(request, message="Saved. Clips without their own look use it.")


@router.post("/settings/looks/{look_id}/rename", response_class=HTMLResponse)
def rename(request: Request, look_id: int, name: str = Form("")) -> HTMLResponse:
    with session_for(request) as session:
        try:
            rename_look(session, look_id, name)
            session.commit()
        except LookError as exc:
            session.rollback()
            return _page(request, error=str(exc))
    return _page(request, message="Renamed.")


@router.post("/settings/looks/{look_id}/delete", response_class=HTMLResponse)
def delete(request: Request, look_id: int) -> HTMLResponse:
    with session_for(request) as session:
        row = session.get(LookRow, look_id)
        if row is not None:
            session.delete(row)
            session.commit()
    return _page(request, message="Removed. Clips that used it use your default look now.")


@router.post("/settings/fonts", response_class=HTMLResponse)
async def add_font(request: Request, font: UploadFile = File(...)) -> HTMLResponse:
    data = await font.read(fonts.MAX_BYTES + 1)
    try:
        added = fonts.add_own(data, font.filename or "")
    except fonts.FontError as exc:
        return _page(request, error=str(exc))
    return _page(request, message=f"Added {added.name}. Choose it in a clip's look.")


@router.post("/settings/fonts/{key}/delete", response_class=HTMLResponse)
def remove_font(request: Request, key: str) -> HTMLResponse:
    if not fonts.remove_own(key):
        raise HTTPException(status_code=404, detail="Font not found")
    return _page(request, message="Removed. Clips that used it are drawn in Instrument Sans.")


@router.get("/looks/sample.png")
def sample(request: Request, look: str = "classic") -> Response:
    """A small picture of a caption in the look, for choosing one."""
    if not REF.match(look):
        raise HTTPException(status_code=404, detail="Look not found")
    with session_for(request) as session:
        found = resolve(look, session)
    if found is None:
        raise HTTPException(status_code=404, detail="Look not found")
    size = (1080, 1080)
    caption = draw.caption(("Grace", "upon", "grace"), 1, size, found.tweaked({"position": 0.5}))
    picture = Image.new("RGBA", size, (58, 64, 74, 255))
    picture.alpha_composite(caption)
    box = caption.getchannel("A").getbbox() or (0, 380, 1080, 700)
    pad = 40
    picture = picture.crop((0, max(0, box[1] - pad), 1080, min(1080, box[3] + pad)))
    picture.thumbnail((360, 360))
    out = io.BytesIO()
    picture.convert("RGB").save(out, "PNG")
    return Response(out.getvalue(), media_type="image/png")
