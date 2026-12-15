from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

import httpx2
import pytest
from typer.testing import CliRunner

from churchclips.builtin import install as install_mod
from churchclips.builtin.catalog import Catalog, Download, load_catalog
from churchclips.builtin.download import DownloadError, download, is_verified
from churchclips.builtin.hardware import (
    Machine,
    parse_meminfo,
    parse_nvidia_smi,
    platform_key,
)
from churchclips.builtin.install import (
    find_server,
    install_model,
    install_server,
    installed_models,
    is_installed,
    model_path,
)
from churchclips.builtin.recommend import recommend
from churchclips.builtin.server import BuiltinServer, ServerError
from churchclips.cli import app
from churchclips.core.settings import Settings, settings_from_dict
from churchclips.llm import LLMError, LLMRequest, get_provider

FAKE_SERVER = Path(__file__).parent / "fakes" / "fake_llama_server.py"
CATALOG = load_catalog()
runner = CliRunner()


def mac(ram: float, disk: float = 500) -> Machine:
    return Machine("darwin", "arm64", ram, "Apple M-test", True, free_disk_gb=disk)


# --- catalog -------------------------------------------------------------------------


def test_catalog_is_pinned_and_complete() -> None:
    assert [m.id for m in CATALOG.models] == [
        "qwen4-35b-a3b",
        "gemma-4-31b",
        "gemma-4-12b-qat",
        "gemma-4-e4b",
    ]
    for m in CATALOG.models:
        assert f"/resolve/{m.revision}/{m.file}" in m.url
        assert m.license == "Apache-2.0"
    for key in ("macos-arm64", "windows-x64-cuda", "windows-x64-cpu", "linux-x64-cpu"):
        assert key in CATALOG.server.builds
    assert len(CATALOG.server.builds["windows-x64-cuda"].files) == 2  # plus the CUDA runtime


def test_every_machine_maps_to_a_build() -> None:
    machines = [
        mac(32),
        Machine("win32", "x64", 32, gpu_name="RTX", vram_gb=8),
        Machine("win32", "x64", 16),
        Machine("linux", "x64", 64, gpu_name="RTX", vram_gb=24),
        Machine("linux", "x64", 64),
        Machine("linux", "arm64", 64),
    ]
    for m in machines:
        key = platform_key(m)
        assert key in CATALOG.server.builds, m
    assert platform_key(Machine("darwin", "x64", 16)) is None  # Intel Macs aren't supported


# --- hardware --------------------------------------------------------------------------


def test_parse_meminfo() -> None:
    assert parse_meminfo("MemTotal:       32768000 kB\nMemFree: 1 kB\n") == pytest.approx(31.25)


def test_parse_nvidia_smi_picks_the_largest_gpu() -> None:
    out = "NVIDIA GeForce RTX 3060 Ti, 8192\nNVIDIA RTX A4000, 16376\n"
    assert parse_nvidia_smi(out) == ("NVIDIA RTX A4000", pytest.approx(15.99, abs=0.01))
    assert parse_nvidia_smi("") is None


# --- recommendations -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ram", "expected"),
    [
        (8, None),
        (16, "gemma-4-e4b"),
        (24, "gemma-4-12b-qat"),
        (32, "gemma-4-12b-qat"),
        (48, "gemma-4-31b"),
        (64, "qwen4-35b-a3b"),
        (128, "qwen4-35b-a3b"),
    ],
)
def test_apple_silicon_recommendations(ram: float, expected: str | None) -> None:
    _, choice, why = recommend(CATALOG, mac(ram))
    assert (choice.model.id if choice else None) == expected
    if expected is None:
        assert "Use Claude, or LM Studio" in why
    if expected == "gemma-4-e4b":
        assert "expect weaker clips" in why


def test_measured_models_show_their_measurements() -> None:
    measured = {m.id: m.memory_gb for m in CATALOG.models if m.memory_measured}
    assert measured == {"gemma-4-12b-qat": 15.0, "gemma-4-e4b": 7.0}


def test_24_gb_mac_gets_12b_with_little_to_spare() -> None:
    _, choice, _ = recommend(CATALOG, mac(24))
    assert choice is not None and (choice.model.id, choice.status) == ("gemma-4-12b-qat", "tight")


def test_nvidia_pc_prefers_a_small_model_on_the_gpu_to_a_slow_one_on_the_cpu() -> None:
    pc = Machine("win32", "x64", 32, gpu_name="RTX 3060 Ti", vram_gb=8, free_disk_gb=500)
    fits, choice, why = recommend(CATALOG, pc)
    status = {f.model.id: f.status for f in fits}
    assert status["gemma-4-12b-qat"] == "slow"  # 15 GB: too big for the card; CPU from 32 GB
    assert status["gemma-4-e4b"] == "tight"  # 7 GB on an 8 GB card
    assert status["qwen4-35b-a3b"] == "too big"
    assert choice is not None and choice.model.id == "gemma-4-e4b"
    assert "expect weaker clips" in why


def test_nvidia_pc_with_a_large_card_runs_on_the_gpu() -> None:
    pc = Machine("linux", "x64", 64, gpu_name="RTX 4090", vram_gb=24, free_disk_gb=500)
    _, choice, _ = recommend(CATALOG, pc)
    assert choice is not None and (choice.model.id, choice.status) == ("gemma-4-12b-qat", "fits")


def test_cpu_only_pc_is_told_it_will_be_slow() -> None:
    pc = Machine("linux", "x64", 32, free_disk_gb=500)
    _, choice, why = recommend(CATALOG, pc)
    assert choice is not None and choice.status == "slow"
    assert "long wait" in why


def test_low_disk() -> None:
    fits, choice, _ = recommend(CATALOG, mac(32, disk=6))
    assert {f.status for f in fits} >= {"no disk"}
    assert choice is not None and choice.model.id == "gemma-4-e4b"  # 4.3 GB still fits on disk
    _, none, _ = recommend(CATALOG, mac(32, disk=2))
    assert none is None


def test_installed_models_dont_need_disk() -> None:
    _, choice, _ = recommend(CATALOG, mac(32, disk=1), installed={"gemma-4-12b-qat"})
    assert choice is not None and choice.model.id == "gemma-4-12b-qat"


# --- downloads -------------------------------------------------------------------------

PAYLOAD = bytes(range(256)) * 4000


def item(data: bytes = PAYLOAD) -> Download:
    return Download(
        url="https://example.test/f.bin", sha256=hashlib.sha256(data).hexdigest(), size=len(data)
    )


def client_serving(data: bytes, seen: list[dict[str, str]]) -> httpx2.Client:
    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(dict(request.headers))
        rng = request.headers.get("range")
        if rng:
            start = int(rng.split("=")[1].rstrip("-"))
            return httpx2.Response(206, content=data[start:])
        return httpx2.Response(200, content=data)

    return httpx2.Client(transport=httpx2.MockTransport(handler))


def test_download_verifies_and_reports_progress(tmp_path: Path) -> None:
    progress: list[tuple[int, int]] = []
    dest = download(item(), tmp_path / "f.bin", lambda d, t: progress.append((d, t)),
                    client_serving(PAYLOAD, []))  # fmt: skip
    assert dest.read_bytes() == PAYLOAD
    assert is_verified(dest, item().sha256)
    assert progress[-1] == (len(PAYLOAD), len(PAYLOAD))
    # Second call: already verified, no request.
    seen: list[dict[str, str]] = []
    download(item(), dest, None, client_serving(PAYLOAD, seen))
    assert seen == []


def test_download_resumes_a_partial_file(tmp_path: Path) -> None:
    dest = tmp_path / "f.bin"
    (tmp_path / "f.bin.part").write_bytes(PAYLOAD[:1000])
    seen: list[dict[str, str]] = []
    download(item(), dest, None, client_serving(PAYLOAD, seen))
    assert seen[0]["range"] == "bytes=1000-"
    assert dest.read_bytes() == PAYLOAD


def test_checksum_mismatch_deletes_the_file(tmp_path: Path) -> None:
    bad = Download(url="https://example.test/f.bin", sha256="0" * 64, size=len(PAYLOAD))
    with pytest.raises(DownloadError, match="did not match"):
        download(bad, tmp_path / "f.bin", None, client_serving(PAYLOAD, []))
    assert list(tmp_path.iterdir()) == []


def test_http_error(tmp_path: Path) -> None:
    client = httpx2.Client(transport=httpx2.MockTransport(lambda r: httpx2.Response(404)))
    with pytest.raises(DownloadError, match="HTTP 404"):
        download(item(), tmp_path / "f.bin", None, client)


# --- install ---------------------------------------------------------------------------


def fake_server_tarball(tmp_path: Path) -> bytes:
    """A tar.gz shaped like a llama.cpp release, with a fake llama-server inside."""
    script = f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_SERVER}" "$@"\n'.encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("llama-b0/llama-server")
        info.size, info.mode = len(script), 0o755
        tar.addfile(info, io.BytesIO(script))
    return buffer.getvalue()


def small_catalog(archive: bytes, model_bytes: bytes) -> Catalog:
    data = CATALOG.model_dump()
    data["server"]["builds"] = {
        "test-build": {
            "description": "test",
            "files": [
                {
                    "url": "https://example.test/llama-b0-bin-test.tar.gz",
                    "sha256": hashlib.sha256(archive).hexdigest(),
                    "size": len(archive),
                }
            ],
        }
    }
    data["models"] = [
        {
            **data["models"][2],
            "sha256": hashlib.sha256(model_bytes).hexdigest(),
            "size": len(model_bytes),
        }
    ]
    return Catalog.model_validate(data)


@pytest.fixture
def offline_downloads(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, bytes]:
    """Serve catalog URLs from memory instead of the network."""
    files: dict[str, bytes] = {}

    def fake_download(item, dest, progress=None, client=None):  # type: ignore[no-untyped-def]
        return download(item, dest, progress, client_serving(files[item.url], []))

    monkeypatch.setattr(install_mod, "download", fake_download)
    return files


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="fake server is a shell script")


@posix_only
def test_install_server_and_model(tmp_path: Path, offline_downloads: dict[str, bytes]) -> None:
    archive, weights = fake_server_tarball(tmp_path), b"GGUF fake weights"
    catalog = small_catalog(archive, weights)
    offline_downloads["https://example.test/llama-b0-bin-test.tar.gz"] = archive
    offline_downloads[catalog.models[0].url] = weights
    models_dir = tmp_path / "models"

    exe = install_server(models_dir, catalog, "test-build")
    assert exe == find_server(models_dir, catalog, "test-build")
    assert exe.name == "llama-server"
    assert not list((models_dir / "downloads").glob("*.tar.gz"))  # archive removed

    model = catalog.models[0]
    assert not is_installed(models_dir, model)
    install_model(models_dir, model)
    assert is_installed(models_dir, model)
    assert model_path(models_dir, model).read_bytes() == weights
    assert [i.model.id for i in installed_models(models_dir, catalog)] == [model.id]


def test_unsafe_archive_is_refused(tmp_path: Path, offline_downloads: dict[str, bytes]) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("../escape")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    archive = buffer.getvalue()
    catalog = small_catalog(archive, b"w")
    offline_downloads["https://example.test/llama-b0-bin-test.tar.gz"] = archive
    with pytest.raises(tarfile.TarError):
        install_server(tmp_path / "models", catalog, "test-build")
    assert not (tmp_path / "escape").exists()


# --- server and provider ---------------------------------------------------------------


def fake_executable(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "llama-server"
    exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_SERVER}" "$@"\n')
    exe.chmod(0o755)
    return exe


@posix_only
def test_server_starts_on_localhost_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = tmp_path / "args.json"
    monkeypatch.setenv("FAKE_LLAMA_RECORD", str(record))
    server = BuiltinServer(
        fake_executable(tmp_path / "bin"),
        tmp_path / "m.gguf",
        "gemma-4-12b-qat",
        context=81920,
        gpu_layers=999,
        reasoning_budget=-1,
        log_path=tmp_path / "logs" / "llama-server.log",
        startup_timeout=20,
    )
    with server:
        assert server.base_url.startswith("http://127.0.0.1:")
        process = server.process
        assert process is not None and process.poll() is None
    assert process.poll() is not None  # stopped
    args = json.loads(record.read_text(encoding="utf-8"))
    assert args[args.index("--host") + 1] == "127.0.0.1"
    assert args[args.index("--ctx-size") + 1] == "81920"
    assert "--no-webui" in args and "--offline" in args
    assert "--reasoning-budget" not in args


@posix_only
def test_server_that_dies_shows_its_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_LLAMA_FAIL", "1")
    server = BuiltinServer(
        fake_executable(tmp_path / "bin"),
        tmp_path / "m.gguf",
        "x",
        context=4096,
        gpu_layers=0,
        reasoning_budget=1000,
        log_path=tmp_path / "server.log",
        startup_timeout=20,
    )
    with pytest.raises(ServerError, match="out of memory"):
        server.start()
    assert server.process is None


def builtin_settings(tmp_path: Path, model: str = "gemma-4-12b-qat") -> Settings:
    return settings_from_dict(
        {
            "paths": {"data_dir": "data", "models_dir": "models"},
            "llm": {
                "provider": "builtin",
                "builtin": {"model": model, "server_build": "test-build"},
            },
        },
        base_dir=tmp_path,
    )


def install_fakes(settings: Settings) -> None:
    """Put a fake server and a 'verified' model where the provider looks for them."""
    models_dir = settings.paths.models_path
    entry = CATALOG.model("gemma-4-12b-qat")
    assert entry is not None
    path = model_path(models_dir, entry)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"weights")
    path.with_name(path.name + ".sha256").write_text(entry.sha256)
    fake_executable(install_mod.server_dir(models_dir, CATALOG, "test-build") / "bin")


@posix_only
def test_builtin_provider_runs_the_server(tmp_path: Path) -> None:
    settings = builtin_settings(tmp_path)
    install_fakes(settings)
    provider = get_provider(settings)
    try:
        assert "started and answered" in provider.check()
        completion = provider.complete(LLMRequest("map", "S", ["T"], {}))
        assert completion.text == '{"ok": true}'
        assert completion.model == "gemma-4-12b-qat"
    finally:
        provider.close()  # type: ignore[attr-defined]
    assert provider.server.process is None  # type: ignore[attr-defined]


def test_builtin_provider_explains_what_is_missing(tmp_path: Path) -> None:
    with pytest.raises(LLMError, match=r"not installed\. Run `churchclips llm install`"):
        get_provider(builtin_settings(tmp_path))
    with pytest.raises(LLMError, match="Unknown built-in model"):
        get_provider(builtin_settings(tmp_path, "nope"))
    with pytest.raises(LLMError, match="No built-in model is set"):
        get_provider(builtin_settings(tmp_path, ""))


# --- CLI -------------------------------------------------------------------------------


@pytest.fixture
def this_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("churchclips.builtin.hardware.detect", lambda path: mac(32))


def test_cli_install_recommends_and_downloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, this_mac: None
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        "churchclips.builtin.install.install_server",
        lambda d, c, build, progress=None: calls.append(f"server:{build}") or d,
    )
    monkeypatch.setattr(
        "churchclips.builtin.install.install_model",
        lambda d, m, progress=None: calls.append(f"model:{m.id}") or d,
    )
    (tmp_path / "churchclips.toml").write_text('[paths]\nmodels_dir = "models"\n')
    result = runner.invoke(app, ["llm", "install", "--yes"])
    assert result.exit_code == 0, result.output
    assert "This computer: Apple M-test, 32 GB memory (shared with the GPU)" in result.output
    assert "* gemma-4-12b-qat" in result.output
    assert "too big" in result.output
    assert calls == ["server:macos-arm64", "model:gemma-4-12b-qat"]
    assert 'provider = "builtin"' in result.output
    assert 'model = "gemma-4-12b-qat"' in result.output


def test_cli_install_asks_first(this_mac: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "churchclips.builtin.install.install_model",
        lambda *a, **k: pytest.fail("downloaded without asking"),
    )
    result = runner.invoke(app, ["llm", "install"], input="n\n")
    assert result.exit_code == 1
    assert "Download Gemma 4 12B QAT" in result.output


def test_cli_install_warns_about_a_model_that_wont_fit(this_mac: None) -> None:
    result = runner.invoke(app, ["llm", "install", "qwen4-35b-a3b"], input="n\n")
    assert result.exit_code == 1
    assert "won't run well here" in result.output


def test_cli_list_and_remove(tmp_path: Path) -> None:
    settings = builtin_settings(tmp_path)
    (tmp_path / "churchclips.toml").write_text(
        '[paths]\nmodels_dir = "models"\n[llm.builtin]\nmodel = "gemma-4-12b-qat"\n'
    )
    assert "No built-in models installed" in runner.invoke(app, ["llm", "list"]).output
    install_fakes(settings)
    listed = runner.invoke(app, ["llm", "list"]).output
    assert "gemma-4-12b-qat" in listed and "(in use)" in listed
    kept = runner.invoke(app, ["llm", "remove", "gemma-4-12b-qat"], input="n\n")
    assert kept.exit_code == 1
    removed = runner.invoke(app, ["llm", "remove", "gemma-4-12b-qat", "--yes"])
    assert "Deleted" in removed.output
    assert "No built-in models installed" in runner.invoke(app, ["llm", "list"]).output
