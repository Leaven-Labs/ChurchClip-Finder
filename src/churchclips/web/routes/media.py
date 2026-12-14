"""The sermon video, served with byte ranges so browsers can play and seek it."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from churchclips.core.models import Sermon
from churchclips.web.routes.common import not_found, session_for

router = APIRouter()


@router.get("/media/sermons/{sermon_id}/video")
def video(request: Request, sermon_id: int) -> FileResponse:
    """Only a video registered in the database, never a path from the request."""
    with session_for(request) as session:
        sermon = session.get(Sermon, sermon_id)
        if sermon is None:
            raise not_found("Sermon")
        proxy = Path(sermon.proxy_path) if sermon.proxy_path else None
        if proxy and proxy.is_file():
            return FileResponse(proxy, media_type="video/mp4")
        source = Path(sermon.source_path)
        if not source.is_file():
            raise HTTPException(404, f"The video is no longer at {source}.")
        if source.stat().st_size != sermon.file_size:
            raise HTTPException(409, "The video file has changed since it was transcribed.")
        media = "video/webm" if source.suffix.lower() == ".webm" else "video/mp4"
        return FileResponse(source, media_type=media)
