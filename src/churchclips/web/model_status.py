"""Which model finds clips, and is it ready? Cheap checks, for the pages.

Claude's credentials are never read here: only whether the ``ant`` command reports a
sign-in, and whether an ANTHROPIC_API_KEY variable exists (not its value).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from churchclips.core.settings import Settings

PROVIDER_NAMES = {
    "builtin": "the built-in model",
    "openai_compatible": "LM Studio",
    "anthropic": "Claude",
}


@dataclass(frozen=True)
class ModelStatus:
    provider: str
    label: str
    """Short, for "Find clips with …"."""
    ready: bool
    detail: str
    """One sentence: what is set up, or what is missing."""


def find_ant() -> Path | None:
    """The Anthropic CLI, also where Homebrew puts it (an app's PATH is short)."""
    extra = ["/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local" / "bin")]
    path = os.pathsep.join([os.environ.get("PATH", ""), *extra])
    found = shutil.which("ant", path=path)
    return Path(found) if found else None


def claude_signed_in(ant: Path | None) -> bool | None:
    """True or False from ``ant auth status``; None when ``ant`` isn't installed."""
    if ant is None:
        return None
    try:
        result = subprocess.run(
            [str(ant), "auth", "status"], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and "(active)" in result.stdout


def lmstudio_models(base_url: str, timeout: float = 3.0) -> list[str]:
    """Models the server offers (embedding models left out). Raises OSError if unreachable."""
    url = base_url.rstrip("/") + "/models"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # a local server
            data = json.load(response).get("data", [])
    except (urllib.error.URLError, ValueError) as exc:
        raise OSError(str(getattr(exc, "reason", exc))) from None
    return [m["id"] for m in data if m.get("id") and "embed" not in m["id"].lower()]


def status(settings: Settings) -> ModelStatus:
    provider = settings.llm.provider
    if provider == "builtin":
        from churchclips.builtin.catalog import load_catalog
        from churchclips.builtin.install import is_installed

        catalog = load_catalog()
        chosen = catalog.model(settings.llm.builtin.model) if settings.llm.builtin.model else None
        if chosen is None:
            return ModelStatus(
                provider, "the built-in model", False, "No built-in model is chosen yet."
            )
        if not is_installed(settings.paths.models_path, chosen):
            return ModelStatus(
                provider, chosen.name, False, f"{chosen.name} is chosen but not downloaded yet."
            )
        return ModelStatus(provider, chosen.name, True, f"{chosen.name}, on this computer.")
    if provider == "openai_compatible":
        cfg = settings.llm.openai_compatible
        if not cfg.model:
            return ModelStatus(provider, "LM Studio", False, "Choose which LM Studio model to use.")
        try:
            names = lmstudio_models(cfg.base_url, timeout=2.0)
        except OSError:
            return ModelStatus(
                provider, f"LM Studio ({cfg.model})", False,
                f"LM Studio isn't answering at {cfg.base_url}. Is its server started?",
            )  # fmt: skip
        if cfg.model not in names:
            return ModelStatus(
                provider, f"LM Studio ({cfg.model})", False,
                f"LM Studio is running but hasn't loaded {cfg.model}.",
            )  # fmt: skip
        return ModelStatus(provider, f"LM Studio ({cfg.model})", True, f"{cfg.model} in LM Studio.")
    if provider == "anthropic":
        model = settings.llm.anthropic.model
        if "ANTHROPIC_API_KEY" in os.environ:  # presence only; the value is never read
            return ModelStatus(
                provider, f"Claude ({model})", True, "Using the API key set for this app."
            )
        signed_in = claude_signed_in(find_ant())
        if signed_in:
            return ModelStatus(
                provider, f"Claude ({model})", True, "Signed in to the Anthropic Console."
            )
        why = (
            "Not signed in to the Anthropic Console yet."
            if signed_in is False
            else "Claude needs a one-time sign-in with Anthropic's free `ant` tool."
        )
        return ModelStatus(provider, f"Claude ({model})", False, why)
    return ModelStatus(provider, provider, False, f"Unknown provider {provider!r}.")


def platform_is_mac() -> bool:
    return sys.platform == "darwin"
