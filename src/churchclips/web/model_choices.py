"""Which models are ready to find clips right now, for the review page's "Run again".

Claude's credentials are never read here: only whether the ``ant`` command reports a
sign-in, and whether an ANTHROPIC_API_KEY variable exists (not its value).
Model names come from servers on the network, so they are treated as plain data.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from churchclips.builtin.catalog import load_catalog
from churchclips.builtin.install import installed_models
from churchclips.core.models import Run
from churchclips.core.settings import Settings
from churchclips.review.service import runs_for
from churchclips.web.model_status import (
    claude_signed_in,
    find_ant,
    lmstudio_models,
    normalize_base_url,
)

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
LM_STUDIO_TIMEOUT = 2.0
ON_THIS_COMPUTER = "on this computer"
ON_YOUR_NETWORK = "on your network"
TO_ANTHROPIC = "sends the transcript's text to Anthropic"


@dataclass(frozen=True)
class ModelChoice:
    id: str
    """"<provider>:<model>". Model ids can hold colons and slashes, so never split it."""
    provider: str
    model: str
    label: str
    where: str
    """"on this computer", "on your network", or "sends the transcript's text to Anthropic"."""


def _where_is_lm_studio(base_url: str) -> str:
    host = urlsplit(normalize_base_url(base_url)).hostname or ""
    return ON_THIS_COMPUTER if host.lower() in LOCAL_HOSTS else ON_YOUR_NETWORK


def _claude_is_ready() -> bool:
    if "ANTHROPIC_API_KEY" in os.environ:  # presence only; the value is never read
        return True
    return bool(claude_signed_in(find_ant()))


def ready_choices(settings: Settings) -> list[ModelChoice]:
    """Built-in models, then LM Studio's, then Claude: each one that could run now."""
    choices = [
        ModelChoice(f"builtin:{i.model.id}", "builtin", i.model.id, i.model.name, ON_THIS_COMPUTER)
        for i in installed_models(settings.paths.models_path, load_catalog())
    ]
    cfg = settings.llm.openai_compatible
    try:
        served = lmstudio_models(cfg.base_url, timeout=LM_STUDIO_TIMEOUT)
    except OSError:
        served = []  # LM Studio isn't running: the other choices still stand
    where = _where_is_lm_studio(cfg.base_url)
    choices += [
        ModelChoice(f"openai_compatible:{m.id}", "openai_compatible", m.id, m.id, where)
        for m in served
    ]
    if _claude_is_ready():
        model = settings.llm.anthropic.model
        choices.append(ModelChoice(f"anthropic:{model}", "anthropic", model, model, TO_ANTHROPIC))
    return choices


def choice_by_id(settings: Settings, choice_id: str) -> ModelChoice | None:
    """The ready choice with exactly this id, or None (it may have gone since the page loaded)."""
    return next((c for c in ready_choices(settings) if c.id == choice_id), None)


@dataclass(frozen=True)
class Option:
    choice: ModelChoice
    selected: bool
    note: str
    """"used last time", and for Claude what it cost: shown after the name."""


def _settings_choice_id(settings: Settings) -> str:
    llm = settings.llm
    model = {
        "builtin": llm.builtin.model,
        "openai_compatible": llm.openai_compatible.model,
        "anthropic": llm.anthropic.model,
    }.get(llm.provider, "")
    return f"{llm.provider}:{model}"


def cost_phrase(cost: float) -> str:
    return "less than $0.01" if cost < 0.01 else f"about ${cost:.2f}"


def _cost_note(cost: float) -> str:
    return f"{cost_phrase(cost)} last time"


def options_for(
    session: Session, settings: Settings, sermon_id: int, choices: list[ModelChoice]
) -> list[Option]:
    """The picker's rows. The model of this sermon's newest finished run is preselected,
    else the one in Settings, else the first."""
    finished = [r for r in runs_for(session, sermon_id) if r.status == "succeeded"]  # newest first
    ids = {c.id for c in choices}

    def id_of(run: Run) -> str:
        return f"{run.provider}:{run.model}"

    last = id_of(finished[0]) if finished and id_of(finished[0]) in ids else None
    preselected = last or (
        _settings_choice_id(settings)
        if _settings_choice_id(settings) in ids
        else (choices[0].id if choices else None)
    )
    options = []
    for c in choices:
        notes = ["used last time"] if c.id == last else []
        if c.provider == "anthropic":
            cost = next(
                (
                    r.estimated_cost
                    for r in finished
                    if id_of(r) == c.id and r.estimated_cost is not None
                ),
                None,
            )
            if cost is not None:
                notes.append(_cost_note(cost))
        options.append(Option(c, c.id == preselected, " · ".join(notes)))
    return options
