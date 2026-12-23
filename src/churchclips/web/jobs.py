"""Background jobs for the review page (preview copies, MP4 export), polled by HTMX."""

from __future__ import annotations

import itertools
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Collection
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
    started: float = field(default_factory=time.monotonic)
    stage_since: float = field(default_factory=time.monotonic)
    span: tuple[float, float, float] | None = None
    """The current step's share of the bar (start, end) and its usual length in seconds."""
    """When the current step began (the page shows how long it has run)."""
    new_run: int | None = None
    """The run it made, until its clips are first looked at (``first_look``)."""
    needs_model: bool = False
    """It failed because no model is set up or reachable: the page links to AI models."""


class Busy(Exception):
    """Another job that uses the model is running, so this one wasn't started."""

    def __init__(self, other: Job) -> None:
        super().__init__(other.kind)
        self.other = other


MODEL_JOBS = ("find", "add", "coldread")
"""The jobs that use the model. Only one of the ones that ask for it runs at a time."""


class Jobs:
    def __init__(self) -> None:
        self._jobs: dict[int, Job] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def all(self) -> list[Job]:
        return list(self._jobs.values())

    def get(self, job_id: int) -> Job | None:
        return self._jobs.get(job_id)

    def first_look(self, run_id: int) -> bool:
        """Whether a search made this run since the app opened and nobody has seen its clips
        yet. Asking counts as looking, so it is true once."""
        with self._lock:
            fresh = [j for j in self._jobs.values() if j.new_run == run_id]
            for job in fresh:
                job.new_run = None
        return bool(fresh)

    def find(self, kind: str, key: str) -> Job | None:
        """The latest job for this (a retry replaces an earlier, finished one)."""
        matches = [j for j in self._jobs.values() if (j.kind, j.key) == (kind, key)]
        return matches[-1] if matches else None

    def start(
        self,
        kind: str,
        key: str,
        work: Callable[[Job], None],
        *,
        unless_running: Collection[str] = (),
    ) -> Job:
        """Start the work, or give the job already running for this kind and key. With
        ``unless_running``, a running job of one of those kinds stops it with ``Busy``. The
        check and the start happen together, so two requests can't both start."""
        with self._lock:
            running = self.find(kind, key)
            if running and running.status == "running":
                return running
            for other in self._jobs.values():
                if other.kind in unless_running and other.status == "running":
                    raise Busy(other)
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


def step(
    job: Job,
    message: str,
    start: float | None = None,
    end: float | None = None,
    expected: float = 120,
) -> None:
    """Show a new step on the page and restart its clock. With start and end, the step
    covers that stretch of the progress bar."""
    if message != job.message:
        job.message = message
        job.stage_since = time.monotonic()
    if start is not None and end is not None:
        job.progress = start
        job.span = (start, end, expected) if end > start else None


def shown_progress(job: Job) -> float:
    """Where the bar stands: exact at each step's start, then easing toward the step's
    end (never reaching it) until the step finishes, so a long step still moves."""
    if job.status != "running":
        return 1.0 if job.status == "done" else job.progress
    if job.span is None:
        return job.progress
    start, end, expected = job.span
    elapsed = max(0.0, time.monotonic() - job.stage_since)
    return start + (end - start) * 0.95 * (1 - math.exp(-elapsed / max(expected, 1)))


@dataclass(frozen=True)
class Scene:
    """What the picture over the progress bar shows."""

    step: str
    """listen, read, propose or check."""
    done: int = 0
    total: int = 0
    """Clips checked so far, in the check step."""
    clock: float = 0.0
    """Seconds since the job began. The page redraws the job every second, so the picture
    picks its motion up from here instead of starting over."""


_STEP = re.compile(r"\(([123]) of 3\)(?:: (\d+) of (\d+) done)?$")


def scene(job: Job) -> Scene | None:
    """The picture for a running search, from the step it is really on. Only the end of the
    message counts: a sermon's own name can say "(1 of 3)"."""
    if job.status != "running" or job.kind not in ("add", "find"):
        return None
    clock = max(0.0, time.monotonic() - job.started)
    found = _STEP.search(job.message)
    if found is None:
        listening = job.kind == "add" and not job.message.endswith("finding clips…")
        return Scene("listen" if listening else "read", clock=clock)
    step = {"1": "read", "2": "propose", "3": "check"}[found[1]]
    return Scene(step, int(found[2] or 0), int(found[3] or 0), clock)


def running_for(job: Job) -> str:
    seconds = int(time.monotonic() - job.stage_since)
    return f"{seconds // 60} min {seconds % 60:02d} s" if seconds >= 60 else f"{seconds} s"
