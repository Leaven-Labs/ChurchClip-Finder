"""Logging setup. Never log secrets such as API keys."""

from __future__ import annotations

import logging

# Chatty libraries: their INFO lines (HTTP requests, migration steps) drown out ours.
_QUIET = ("alembic", "httpx", "httpx2", "httpcore", "huggingface_hub")


def setup_logging(level: str | int = "INFO") -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    quiet_libraries()


def quiet_libraries() -> None:
    """Keep these libraries' web addresses out of the log: the address a video is uploaded
    to works like a key."""
    for name in _QUIET:
        logging.getLogger(name).setLevel(logging.WARNING)
