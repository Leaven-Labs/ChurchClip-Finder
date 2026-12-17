"""The AI models page: choose and set up the model that finds clips."""

from __future__ import annotations

import json
import subprocess
from html import escape

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from churchclips.core.config_file import settings_file, update_config
from churchclips.core.settings import SettingsError
from churchclips.web.app import templates
from churchclips.web.jobs import Job
from churchclips.web.model_status import (
    claude_signed_in,
    find_ant,
    lmstudio_models,
    normalize_base_url,
    status,
)
from churchclips.web.routes.common import settings_of

router = APIRouter()


def model_context(request: Request) -> dict:
    """What the AI models page shows."""
    from churchclips.builtin.catalog import load_catalog
    from churchclips.builtin.hardware import detect, platform_key
    from churchclips.builtin.install import installed_models, lacks_helper
    from churchclips.builtin.recommend import recommend

    s = settings_of(request)
    catalog = load_catalog()
    models_dir = s.paths.models_path
    installed = {i.model.id for i in installed_models(models_dir, catalog)}
    try:
        machine = detect(models_dir)
        fits, choice, why = recommend(catalog, machine, installed)
        described = machine.describe()
        build = s.llm.builtin.server_build or platform_key(machine)
    except Exception:  # an unusual machine: still let them choose
        fits, choice, why, described, build = [], None, "", "", None
    jobs = request.app.state.jobs
    ant = find_ant()
    return {
        "s": s,
        "status": status(s),
        "fits": fits,
        "choice": choice.model.id if choice else None,
        "why": why,
        "machine": described,
        "installed": installed,
        "lacks_helper": {m.id for m in catalog.models if lacks_helper(models_dir, m, build)},
        "install_jobs": {m.id: jobs.find("install", m.id) for m in catalog.models},
        "ant": ant,
        "claude_signed_in": claude_signed_in(ant) if s.llm.provider != "anthropic" else None,
    }


def _section(request: Request, message: str | None = None, error: str | None = None):  # type: ignore[no-untyped-def]
    return templates.TemplateResponse(
        request,
        "partials/model_setup.html",
        {**model_context(request), "message": message, "error": error},
    )


@router.get("/settings/models", response_class=HTMLResponse)
def models_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "models.html", model_context(request))


@router.get("/settings/model/section", response_class=HTMLResponse)
def section(request: Request) -> HTMLResponse:
    return _section(request)


@router.post("/settings/model", response_class=HTMLResponse)
def save_model(
    request: Request,
    provider: str = Form(...),
    builtin_model: str = Form(""),
    lm_url: str = Form(""),
    lm_model: str = Form(""),
    claude_model: str = Form(""),
) -> HTMLResponse:
    current = settings_of(request)
    changes: dict[str, dict] = {"llm": {"provider": provider}}
    if builtin_model:
        changes["llm.builtin"] = {"model": builtin_model}
    if lm_url.strip():
        changes["llm.openai_compatible"] = {"base_url": normalize_base_url(lm_url)}
        if lm_model.strip():
            changes["llm.openai_compatible"]["model"] = lm_model.strip()
    if claude_model.strip():
        changes["llm.anthropic"] = {"model": claude_model.strip()}
    path = settings_file(current)
    try:
        updated = update_config(path, changes)
    except SettingsError as exc:
        return _section(request, error=f"Not saved: {str(exc).splitlines()[-1]}")
    request.app.state.settings = current.model_copy(
        update={"llm": updated.llm, "config_file": path}
    )
    return _section(request, message="Saved. New sermons use this model.")


@router.get("/settings/model/check", response_class=HTMLResponse)
def check_model(request: Request) -> HTMLResponse:
    """Can the chosen model be reached and answer? (The built-in one is started briefly.)"""
    from churchclips.llm import LLMError, get_provider

    provider = None
    try:
        provider = get_provider(settings_of(request))
        message, ok = provider.check(), True
    except LLMError as exc:
        message, ok = str(exc), False
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()
    css = "notice ok" if ok else "notice no"
    return HTMLResponse(f'<p class="{css}">{escape(message)}</p>')


@router.get("/settings/model/lmstudio", response_class=HTMLResponse)
def lmstudio_options(request: Request, lm_url: str = "") -> HTMLResponse:
    """The models an LM Studio (or other OpenAI-compatible) server offers, as options,
    loaded ones first; a reason, in plain words, when it can't be reached."""
    url = normalize_base_url(lm_url or settings_of(request).llm.openai_compatible.base_url)
    current = settings_of(request).llm.openai_compatible.model
    try:
        models = lmstudio_models(url, timeout=5)
    except OSError as exc:
        return HTMLResponse(
            f'<option value="{escape(current)}">{escape(current or "(none)")}</option>'
            f"<option disabled>{escape(str(exc))}</option>",
            headers={"HX-Trigger": json.dumps({"lmstudio-error": str(exc)})},
        )
    if not models:
        return HTMLResponse("<option disabled>LM Studio has no models yet</option>")
    chosen = current if current in {m.id for m in models} else models[0].id
    options = "".join(
        f'<option value="{escape(m.id)}"{" selected" if m.id == chosen else ""}>'
        f"{escape(m.id)}{'' if m.loaded in (True, None) else ' (not loaded yet)'}</option>"
        for m in models
    )
    return HTMLResponse(options, headers={"HX-Trigger": json.dumps({"lmstudio-ok": len(models)})})


@router.post("/settings/model/install/{model_id}", response_class=HTMLResponse)
def install(request: Request, model_id: str) -> HTMLResponse:
    from churchclips.builtin.catalog import load_catalog
    from churchclips.builtin.hardware import detect, platform_key
    from churchclips.builtin.install import install_helper, install_model, install_server

    settings = settings_of(request)
    catalog = load_catalog()
    model = catalog.model(model_id)
    if model is None:
        return _section(request, error=f"Unknown model {model_id}.")
    models_dir = settings.paths.models_path

    def work(job: Job) -> None:
        build = settings.llm.builtin.server_build or platform_key(detect(models_dir))
        if build is None:
            raise RuntimeError("There is no built-in model server for this computer.")
        job.message = "Downloading the model server"
        install_server(models_dir, catalog, build)

        def downloading(done: int, total: int) -> None:
            job.progress = done / total if total else 0.0
            job.message = f"Downloading {model.name}: {done / 2**30:.1f} of {total / 2**30:.1f} GB"

        def helper(done: int, total: int) -> None:
            job.progress = done / total if total else 0.0
            job.message = f"Downloading the speed-up: {done / 1e6:.0f} of {total / 1e6:.0f} MB"

        install_model(models_dir, model, downloading)
        install_helper(models_dir, model, build, helper)
        job.message = f"{model.name} is installed."

    request.app.state.jobs.start("install", model_id, work)
    return _section(request)


@router.post("/settings/model/remove/{model_id}", response_class=HTMLResponse)
def remove(request: Request, model_id: str) -> HTMLResponse:
    from churchclips.builtin.catalog import load_catalog
    from churchclips.builtin.install import remove_model

    model = load_catalog().model(model_id)
    if model is None:
        return _section(request, error=f"Unknown model {model_id}.")
    remove_model(settings_of(request).paths.models_path, model)
    return _section(request, message=f"{model.name} was removed from this computer.")


@router.post("/settings/model/claude/sign-in", response_class=HTMLResponse)
def claude_sign_in(request: Request) -> HTMLResponse:
    """Start ``ant auth login``: it opens the browser to the Anthropic Console sign-in.
    The ant tool keeps the sign-in; this app never sees or stores it."""
    ant = find_ant()
    if ant is None:
        return _section(
            request, error="Install Anthropic's `ant` tool first (the steps are below)."
        )
    try:
        subprocess.Popen(
            [str(ant), "auth", "login"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )  # fmt: skip
    except OSError as exc:
        return _section(request, error=f"Couldn't start the sign-in: {exc}")
    return _section(
        request,
        message="Your browser opened the Anthropic Console sign-in. When it says you're "
        "signed in, press Check it works.",
    )
