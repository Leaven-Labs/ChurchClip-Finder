"""Is there a newer version? Asks GitHub's public list of releases, at most once a day.

Nothing about the user or their sermons is sent: it is one unauthenticated GET of the
repository's releases. Turned off with ``[updates] check = false`` (or in Settings).
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

from packaging.version import InvalidVersion, Version

from churchclips import __version__
from churchclips.core.settings import Settings

log = logging.getLogger(__name__)
DAY = 24 * 3600


@dataclass(frozen=True)
class Update:
    version: str
    url: str
    """The release's page, where the installers are."""


def newer_release(releases: list[dict], current: str = __version__) -> Update | None:
    """The newest published release above ``current``. Test releases (alpha, beta) count
    only while ``current`` is a test release itself."""
    try:
        mine = Version(current)
    except InvalidVersion:
        return None
    best: tuple[Version, dict] | None = None
    for r in releases:
        if r.get("draft"):
            continue
        try:
            v = Version(str(r.get("tag_name", "")).lstrip("v"))
        except InvalidVersion:
            continue
        if v.is_prerelease and not mine.is_prerelease:
            continue
        if v > mine and (best is None or v > best[0]):
            best = (v, r)
    if best is None:
        return None
    return Update(str(best[1]["tag_name"]).lstrip("v"), str(best[1].get("html_url", "")))


def _cache(settings: Settings) -> Path:
    return settings.paths.data_dir / "logs" / "update-check.json"


def check(settings: Settings, *, force: bool = False, timeout: float = 5.0) -> Update | None:
    """The newer version, if any. Uses the day's earlier answer unless ``force``."""
    if not settings.updates.check:
        return None
    cache = _cache(settings)
    if not force:
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if time.time() - saved["checked"] < DAY and saved.get("current") == __version__:
                return Update(**saved["update"]) if saved.get("update") else None
        except (OSError, ValueError, KeyError, TypeError):
            pass
    url = f"https://api.github.com/repos/{settings.updates.repository}/releases?per_page=20"
    request = urllib.request.Request(
        url, headers={"Accept": "application/vnd.github+json", "User-Agent": "ChurchClips-Finder"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            releases = json.load(response)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log.info("Couldn't check for a new version: %s", exc)
        return None
    update = newer_release(releases if isinstance(releases, list) else [], __version__)
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(
            json.dumps(
                {
                    "checked": time.time(),
                    "current": __version__,
                    "update": asdict(update) if update else None,
                }
            ),
            encoding="utf-8",
        )
    except OSError:
        pass
    return update
