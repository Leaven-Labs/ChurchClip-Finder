"""Installing the llama.cpp server and the models, and finding what is installed."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from churchclips.builtin.catalog import Catalog, CatalogModel
from churchclips.builtin.download import Progress, download, is_verified


class InstallError(RuntimeError):
    pass


SERVER_NAME = "llama-server.exe" if sys.platform == "win32" else "llama-server"


def server_dir(models_dir: Path, catalog: Catalog, build: str) -> Path:
    return models_dir / "llama.cpp" / f"{catalog.server.tag}-{build}"


def find_server(models_dir: Path, catalog: Catalog, build: str) -> Path | None:
    folder = server_dir(models_dir, catalog, build)
    if not folder.is_dir():
        return None
    return next(iter(sorted(folder.rglob(SERVER_NAME))), None)


def model_path(models_dir: Path, model: CatalogModel) -> Path:
    return models_dir / model.id / model.file


def is_installed(models_dir: Path, model: CatalogModel) -> bool:
    return is_verified(model_path(models_dir, model), model.sha256)


def measured_here(build: str | None) -> bool:
    """The speedups (helper model, checks side by side) were measured on Apple Silicon only."""
    return build is not None and build.startswith("macos-arm64")


def helper_path(models_dir: Path, model: CatalogModel) -> Path | None:
    """The model's downloaded helper, or None. The model works without it."""
    if model.helper is None:
        return None
    path = models_dir / model.id / model.helper.filename
    return path if is_verified(path, model.helper.sha256) else None


def lacks_helper(models_dir: Path, model: CatalogModel, build: str | None) -> bool:
    """Installed before its helper was offered, on a computer where the helper is used."""
    return (
        model.helper is not None
        and measured_here(build)
        and is_installed(models_dir, model)
        and helper_path(models_dir, model) is None
    )


@dataclass(frozen=True)
class Installed:
    model: CatalogModel
    path: Path
    size_gb: float


def installed_models(models_dir: Path, catalog: Catalog) -> list[Installed]:
    return [
        Installed(m, model_path(models_dir, m), m.size_gb)
        for m in catalog.models
        if is_installed(models_dir, m)
    ]


def _extract(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            root = dest.resolve()
            for name in z.namelist():
                target = (dest / name).resolve()
                if root not in target.parents and target != root:
                    raise InstallError(f"{archive.name} has an unsafe path: {name}")
            z.extractall(dest)
    else:
        with tarfile.open(archive) as t:
            t.extractall(dest, filter="data")  # refuses paths outside dest and devices


def install_server(
    models_dir: Path, catalog: Catalog, build: str, progress: Progress | None = None
) -> Path:
    """Download, verify and unpack the llama-server build; return the executable."""
    existing = find_server(models_dir, catalog, build)
    if existing:
        return existing
    spec = catalog.server.builds.get(build)
    if spec is None:
        raise InstallError(f"No llama-server build named {build!r} in the catalog.")
    downloads = models_dir / "downloads"
    folder = server_dir(models_dir, catalog, build)
    staging = folder.with_name(folder.name + ".partial")
    shutil.rmtree(staging, ignore_errors=True)
    for item in spec.files:
        archive = download(item, downloads / item.filename, progress)
        _extract(archive, staging)
    executable = next(iter(sorted(staging.rglob(SERVER_NAME))), None)
    if executable is None:
        raise InstallError(f"The {build} build has no {SERVER_NAME}.")
    if sys.platform != "win32":
        for f in executable.parent.iterdir():
            if f.is_file() and (f.name.startswith("llama-") or f.suffix in (".dylib", ".so")):
                f.chmod(f.stat().st_mode | 0o755)
    try:
        subprocess.run([str(executable), "--version"], capture_output=True, timeout=60, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise InstallError(f"llama-server would not start on this machine: {exc}") from None
    shutil.rmtree(folder, ignore_errors=True)
    staging.replace(folder)
    for item in spec.files:  # the unpacked copy is what's kept
        (downloads / item.filename).unlink(missing_ok=True)
        (downloads / (item.filename + ".sha256")).unlink(missing_ok=True)
    found = find_server(models_dir, catalog, build)
    assert found is not None
    return found


def install_model(models_dir: Path, model: CatalogModel, progress: Progress | None = None) -> Path:
    return download(model.download, model_path(models_dir, model), progress)


def install_helper(
    models_dir: Path, model: CatalogModel, build: str | None, progress: Progress | None = None
) -> Path | None:
    """Download the model's helper where it is used; None where there is nothing to add."""
    if not lacks_helper(models_dir, model, build):
        return helper_path(models_dir, model)
    assert model.helper is not None
    return download(model.helper, models_dir / model.id / model.helper.filename, progress)


def remove_model(models_dir: Path, model: CatalogModel) -> bool:
    folder = models_dir / model.id
    if not folder.exists():
        return False
    shutil.rmtree(folder)
    return True


def environment_for(executable: Path) -> dict[str, str]:
    """Let the server find the libraries unpacked next to it."""
    env = dict(os.environ)
    if sys.platform == "win32":
        env["PATH"] = f"{executable.parent}{os.pathsep}{env.get('PATH', '')}"
    elif sys.platform != "darwin":
        env["LD_LIBRARY_PATH"] = f"{executable.parent}{os.pathsep}{env.get('LD_LIBRARY_PATH', '')}"
    return env
