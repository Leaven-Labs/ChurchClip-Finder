"""The pinned downloads for `churchclips llm install` (catalog.json)."""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

CATALOG = Path(__file__).with_name("catalog.json")
SHA256 = r"^[0-9a-f]{64}$"


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Download(_Item):
    url: str = Field(pattern=r"^https://")
    sha256: str = Field(pattern=SHA256)
    size: int = Field(gt=0)

    @property
    def filename(self) -> str:
        return self.url.rsplit("/", 1)[-1]


class ServerBuild(_Item):
    description: str
    files: list[Download] = Field(min_length=1)


class Server(_Item):
    name: str
    tag: str
    license: str
    builds: dict[str, ServerBuild]


class CatalogModel(_Item):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9.-]*$")
    name: str
    family: str
    repo: str
    revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    file: str
    url: str = Field(pattern=r"^https://huggingface\.co/")
    sha256: str = Field(pattern=SHA256)
    size: int = Field(gt=0)
    license: str
    memory_gb: float = Field(gt=0)
    """Memory the model needs at the default context: file, context cache and overhead."""
    memory_measured: bool = False
    """True when memory_gb was measured on a real machine, False when estimated."""
    parallel: int = Field(default=1, ge=1)
    """Short checks to run at the same time: the fastest measured, or 1 if not measured."""
    helper: Download | None = None
    """A small companion model that guesses the next words; the model itself accepts or
    replaces every guess, so it still chooses each word. Only where measured faster."""
    last_resort: bool = False
    notes: str = ""

    @property
    def size_gb(self) -> float:
        return self.size / 2**30

    @property
    def download(self) -> Download:
        return Download(url=self.url, sha256=self.sha256, size=self.size)


class Catalog(_Item):
    server: Server
    models: list[CatalogModel]
    """Best first."""

    def model(self, model_id: str) -> CatalogModel | None:
        return next((m for m in self.models if m.id == model_id), None)


@cache
def load_catalog(path: Path = CATALOG) -> Catalog:
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("_comment", None)
    return Catalog.model_validate(data)
