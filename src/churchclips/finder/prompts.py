"""Versioned prompt files (``prompts/<name>_v<N>.md``). Never edit a released version."""

from __future__ import annotations

from functools import cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).parent / "prompts"


class PromptError(ValueError):
    pass


@cache
def load_prompt(name: str, version: str) -> str:
    path = PROMPTS_DIR / f"{name}_{version}.md"
    if not path.is_file():
        raise PromptError(f"No prompt {name} {version} (expected {path.name} in finder/prompts).")
    return path.read_text(encoding="utf-8").strip()


def fill(template: str, **values: object) -> str:
    """Replace ``{name}`` placeholders. Plain replacement, so JSON braces are safe."""
    for key, value in values.items():
        template = template.replace("{" + key + "}", str(value))
    return template
