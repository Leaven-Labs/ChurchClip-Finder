"""Running llama-server on 127.0.0.1 for as long as the finder needs it."""

from __future__ import annotations

import logging
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import IO

from churchclips.builtin.install import environment_for

log = logging.getLogger(__name__)


class ServerError(RuntimeError):
    pass


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _tail(path: Path, lines: int = 12) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return "(no log)"


class BuiltinServer:
    def __init__(
        self,
        executable: Path,
        model: Path,
        alias: str,
        *,
        context: int,
        gpu_layers: int,
        reasoning_budget: int,
        log_path: Path,
        startup_timeout: float = 600,
    ) -> None:
        self.executable = executable
        self.model = model
        self.alias = alias
        self.context = context
        self.gpu_layers = gpu_layers
        self.reasoning_budget = reasoning_budget
        self.log_path = log_path
        self.startup_timeout = startup_timeout
        self.process: subprocess.Popen[bytes] | None = None
        self._log: IO[bytes] | None = None
        self.port = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def command(self) -> list[str]:
        cmd = [
            str(self.executable),
            "--model", str(self.model),
            "--alias", self.alias,
            "--host", "127.0.0.1",
            "--port", str(self.port),
            "--ctx-size", str(self.context),
            "--n-gpu-layers", str(self.gpu_layers),
            "--parallel", "1",
            "--jinja",
            "--no-webui",
            "--offline",
        ]  # fmt: skip
        if self.reasoning_budget >= 0:
            cmd += ["--reasoning-budget", str(self.reasoning_budget)]
        return cmd

    def start(self) -> str:
        if self.process is not None:
            return self.base_url
        self.port = free_port()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = self.log_path.open("ab")
        log.info("Starting the built-in model (%s); loading can take a minute", self.alias)
        self.process = subprocess.Popen(
            self.command(),
            stdout=self._log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=environment_for(self.executable),
        )
        deadline = time.monotonic() + self.startup_timeout
        health = f"http://127.0.0.1:{self.port}/health"
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                code = self.process.returncode
                self.stop()
                raise ServerError(
                    f"The built-in model server stopped while starting (exit {code}). "
                    f"Last lines of {self.log_path}:\n{_tail(self.log_path)}"
                )
            try:
                with urllib.request.urlopen(health, timeout=5) as response:
                    if response.status == 200:
                        log.info("Built-in model ready on 127.0.0.1:%d", self.port)
                        return self.base_url
            except (urllib.error.URLError, OSError):
                pass  # still loading (503) or not listening yet
            time.sleep(0.5)
        self.stop()
        raise ServerError(
            f"The built-in model server did not become ready within "
            f"{self.startup_timeout:.0f} s. See {self.log_path}."
        )

    def stop(self) -> None:
        process, self.process = self.process, None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=15)
        if self._log is not None:
            self._log.close()
            self._log = None

    def __enter__(self) -> BuiltinServer:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()
