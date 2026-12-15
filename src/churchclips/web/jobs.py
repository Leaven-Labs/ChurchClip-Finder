"""Background jobs for the review page (preview copies, MP4 export), polled by HTMX."""

from __future__ import annotations

import itertools
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


@dataclass
class Job:
    id: int
    kind: str
    key: str
    """What the job is for (sermon id, run id), so a second click reuses it."""
    status: str = "running"
    """running, done or failed."""
    progress: float = 0.0
    message: str = ""
    result: list[str] = field(default_factory=list)
    link: str | None = None
    """Where to go when the job is done (e.g. the new sermon's review page)."""
    link_label: str = "Open"
    stage_since: float = field(default_factory=time.monotonic)
    """When the current step began (the page shows how long it has run)."""
    needs_model: bool = False
    """It failed because no model is set up or reachable: the page links to AI models."""


class Jobs:
    def __init__(self) -> None:
        self._jobs: dict[int, Job] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def all(self) -> list[Job]:
        return list(self._jobs.values())

    def get(self, job_id: int) -> Job | None:
        return self._jobs.get(job_id)

    def find(self, kind: str, key: str) -> Job | None:
        """The latest job for this (a retry replaces an earlier, finished one)."""
        matches = [j for j in self._jobs.values() if (j.kind, j.key) == (kind, key)]
        return matches[-1] if matches else None

    def start(self, kind: str, key: str, work: Callable[[Job], None]) -> Job:
        with self._lock:
            running = self.find(kind, key)
            if running and running.status == "running":
                return running
            job = Job(next(self._ids), kind, key)
            self._jobs[job.id] = job

        def run() -> None:
            try:
                work(job)
                job.status, job.progress = "done", 1.0
            except Exception as exc:  # shown on the page
                log.exception("%s job failed", kind)
                job.status, job.message = "failed", str(exc)

        threading.Thread(target=run, daemon=True, name=f"{kind}-{job.id}").start()
        return job


def step(job: Job, message: str) -> None:
    """Show a new step on the page and restart its clock."""
    if message != job.message:
        job.message = message
        job.stage_since = time.monotonic()


def running_for(job: Job) -> str:
    seconds = int(time.monotonic() - job.stage_since)
    return f"{seconds // 60} min {seconds % 60:02d} s" if seconds >= 60 else f"{seconds} s"
