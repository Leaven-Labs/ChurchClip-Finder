"""Changing a few settings in the config file, keeping everything else in it.

The review app's Settings page uses this. Comments, ordering and other keys in the
file are preserved (tomlkit); the result is validated before it replaces the file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import tomlkit

from churchclips.core import settings as settings_module
from churchclips.core.settings import (
    DEFAULT_CONFIG_NAME,
    Settings,
    SettingsError,
    load_settings,
)

HEADER = (
    "ChurchClips Finder settings. The review app's Settings page writes some of\n"
    "these; you can also edit this file by hand. See churchclips.example.toml for\n"
    "everything that can go here."
)


def settings_file(settings: Settings) -> Path:
    """Where the Settings page saves: the config file in use, else the one in the
    default data folder (which the app reads automatically)."""
    # Looked up at call time (not imported by name), so tests can redirect it.
    return settings.config_file or settings_module.default_data_dir() / DEFAULT_CONFIG_NAME


def update_config(path: Path, changes: dict[str, dict[str, Any]]) -> Settings:
    """Set ``changes`` ({section: {key: value}}) in the file, validate the whole file,
    and only then replace it. Returns the new settings; raises SettingsError and leaves
    the file as it was when the result would be invalid."""
    if path.is_file():
        document = tomlkit.parse(path.read_text(encoding="utf-8"))
    else:
        document = tomlkit.document()
        for line in HEADER.splitlines():
            document.add(tomlkit.comment(line))
        document.add(tomlkit.nl())
    for section, values in changes.items():
        # Dotted names reach nested tables: "llm.builtin" is [llm.builtin].
        table: Any = document
        for part in section.split("."):
            if part not in table:
                table[part] = tomlkit.table(is_super_table=table is document and "." in section)
            table = table[part]
        for key, value in values.items():
            table[key] = value
    text = tomlkit.dumps(document)
    path.parent.mkdir(parents=True, exist_ok=True)
    candidate = path.with_name(path.name + ".partial")
    candidate.write_text(text, encoding="utf-8")
    try:
        load_settings(candidate)  # validate the whole file before it replaces the old one
    except SettingsError:
        candidate.unlink(missing_ok=True)
        raise
    candidate.replace(path)
    return load_settings(path)
