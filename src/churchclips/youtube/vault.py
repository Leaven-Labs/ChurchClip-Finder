"""Where the YouTube sign-in is kept: the operating system's own keychain.

The Keychain on a Mac, Credential Manager on Windows, the Secret Service on Linux. They
encrypt with the person's login, so a copy of the app's folder holds no sign-in. Without a
keychain the app refuses to save one; it never falls back to a file.

Adapted from Stream Scheduler's vault.py (MIT, the same author).
"""

from __future__ import annotations

import contextlib
import sys
from typing import Any

SERVICE = "ChurchClips Finder"
CLIENT_SECRET = "youtube:client_secret"
REFRESH_TOKEN = "youtube:refresh_token"


class VaultError(Exception):
    """The keychain can't be used. The message never holds what was being saved."""


class Vault:
    """The system keychain, through the ``keyring`` library."""

    def _keyring(self) -> Any:
        import keyring
        from keyring.backends import fail

        try:
            backend = keyring.get_keyring()
        except Exception as exc:
            raise VaultError(f"The keychain can't be used ({type(exc).__name__}).") from None
        name = f"{type(backend).__module__}.{type(backend).__name__}".lower()
        # Only a real, encrypted keychain will do.
        if isinstance(backend, fail.Keyring) or "plaintext" in name or "null" in name:
            raise VaultError(
                "This computer has no keychain to keep the sign-in in. On Linux, install and "
                "unlock GNOME Keyring or KWallet, then try again."
            )
        return backend

    def available(self) -> str:
        """Empty when the keychain can be used, else why not."""
        try:
            self._keyring()
        except VaultError as exc:
            return str(exc)
        return ""

    def where(self) -> str:
        return {"win32": "Windows Credential Manager", "darwin": "the Mac's Keychain"}.get(
            sys.platform, "the system keyring"
        )

    def set(self, name: str, value: str) -> None:
        backend = self._keyring()
        try:
            backend.set_password(SERVICE, name, value)
        except Exception as exc:
            raise VaultError(
                f"The keychain refused to save the sign-in ({type(exc).__name__})."
            ) from None

    def get(self, name: str) -> str | None:
        """The saved value, or None when there is none."""
        backend = self._keyring()
        try:
            return backend.get_password(SERVICE, name) or None
        except Exception as exc:
            raise VaultError(
                f"The keychain could not be read ({type(exc).__name__}). Is it unlocked?"
            ) from None

    def remove(self, name: str) -> None:
        """Forget one value. Nothing happens when it was never saved."""
        if self.get(name) is None:
            return
        try:
            self._keyring().delete_password(SERVICE, name)
        except Exception as exc:
            raise VaultError(
                f"The keychain refused to remove the sign-in ({type(exc).__name__})."
            ) from None


class MemoryVault(Vault):
    """Keeps values in memory only, for tests."""

    def __init__(self) -> None:
        self._kept: dict[str, str] = {}

    def available(self) -> str:
        return ""

    def set(self, name: str, value: str) -> None:
        self._kept[name] = value

    def get(self, name: str) -> str | None:
        return self._kept.get(name)

    def remove(self, name: str) -> None:
        with contextlib.suppress(KeyError):
            del self._kept[name]
