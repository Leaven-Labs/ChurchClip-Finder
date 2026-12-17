"""The built-in local model: llama-server started by the app, reached like LM Studio."""

from __future__ import annotations

import atexit
import logging
import threading

from churchclips.builtin.catalog import load_catalog
from churchclips.builtin.hardware import detect, platform_key
from churchclips.builtin.install import (
    find_server,
    helper_path,
    is_installed,
    measured_here,
    model_path,
)
from churchclips.builtin.server import BuiltinServer, ServerError
from churchclips.core.settings import OpenAICompatibleSettings, Settings
from churchclips.llm.base import Completion, LLMError, LLMRequest
from churchclips.llm.openai_compatible import Local

log = logging.getLogger(__name__)

INSTALL_HINT = "Run `churchclips llm install` to choose and download one."


class Builtin:
    """The server runs in one of two setups. Whole-sermon passes run one at a time, with
    the helper model when there is one; the short checks run side by side without it (it
    slows them). Changing setup restarts the server, which takes about a second."""

    name = "builtin"

    def __init__(self, settings: Settings, model: str | None = None) -> None:
        self.settings = settings
        b = settings.llm.builtin
        catalog = load_catalog()
        model_id = model or b.model
        if not model_id:
            raise LLMError(f"No built-in model is set (llm.builtin.model). {INSTALL_HINT}")
        entry = catalog.model(model_id)
        if entry is None:
            known = ", ".join(m.id for m in catalog.models)
            raise LLMError(f"Unknown built-in model {model_id!r}. Choose from: {known}.")
        models_dir = settings.paths.models_path
        if not is_installed(models_dir, entry):
            raise LLMError(f"The built-in model {model_id} is not installed. {INSTALL_HINT}")
        build = b.server_build or platform_key(detect(models_dir))
        executable = find_server(models_dir, catalog, build) if build else None
        if executable is None:
            raise LLMError(f"The built-in model server is not installed. {INSTALL_HINT}")
        self.model = model_id
        measured = measured_here(build)
        self.parallel = b.parallel or (entry.parallel if measured else 1)
        self.helper = helper_path(models_dir, entry) if measured else None
        self.server = BuiltinServer(
            executable,
            model_path(models_dir, entry),
            model_id,
            context=b.context,
            gpu_layers=b.gpu_layers,
            reasoning_budget=b.reasoning_budget,
            helper=self.helper,
            log_path=settings.paths.data_dir / "logs" / "llama-server.log",
            startup_timeout=b.startup_timeout_seconds,
        )
        self._local: Local | None = None
        self._changing = threading.Lock()
        atexit.register(self.close)

    def _ensure(self, checks: bool = False) -> Local:
        """The running server, in the setup for short checks or for whole-sermon passes.
        The finder never mixes the two, so a restart can't cut off another call."""
        with self._changing:
            setup = (self.parallel, None) if checks else (1, self.helper)
            if self._local is not None and setup != (self.server.parallel, self.server.helper):
                self.close()
            self.server.parallel, self.server.helper = setup
            return self._start()

    def _start(self) -> Local:
        if self._local is None:
            try:
                url = self.server.start()
            except ServerError as exc:
                if self.server.helper is None:
                    raise LLMError(str(exc)) from None
                log.warning("The helper model didn't load; going on without it: %s", exc)
                self.helper = self.server.helper = None
                return self._start()
            b = self.settings.llm.builtin
            self._local = Local(
                OpenAICompatibleSettings(
                    base_url=url,
                    model=self.model,
                    max_tokens=b.max_tokens,
                    timeout_seconds=b.timeout_seconds,
                )
            )
        return self._local

    def complete(self, request: LLMRequest) -> Completion:
        return self._ensure(checks=request.light).complete(request)

    def check(self) -> str:
        self._ensure().check()
        return f"Built-in model {self.model} started and answered on 127.0.0.1."

    def close(self) -> None:
        self.server.stop()
        self._local = None
