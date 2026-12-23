"""Where the YouTube sign-in is kept: the system keychain, never a file or a log."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from keyring.backend import KeyringBackend
from keyring.backends import fail

from churchclips import desktop
from churchclips.core.log import quiet_libraries
from churchclips.core.settings import Settings, SettingsError, settings_from_dict
from churchclips.youtube.vault import CLIENT_SECRET, REFRESH_TOKEN, MemoryVault, Vault, VaultError


class Working(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        self.kept: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.kept.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.kept[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        del self.kept[service, username]


class PlaintextKeyring(Working):
    pass


class Broken(Working):
    def get_password(self, service: str, username: str) -> str | None:
        raise RuntimeError("s3cret")

    def set_password(self, service: str, username: str, password: str) -> None:
        raise RuntimeError(password)


def use(monkeypatch: pytest.MonkeyPatch, backend: KeyringBackend) -> Vault:
    monkeypatch.setattr("keyring.get_keyring", lambda: backend)
    return Vault()


def test_secrets_are_kept_under_the_apps_own_name(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = Working()
    vault = use(monkeypatch, backend)
    assert vault.available() == ""
    assert vault.get(REFRESH_TOKEN) is None
    vault.set(REFRESH_TOKEN, "abc")
    assert backend.kept == {("ChurchClips Finder", REFRESH_TOKEN): "abc"}
    assert vault.get(REFRESH_TOKEN) == "abc"
    vault.remove(REFRESH_TOKEN)
    vault.remove(REFRESH_TOKEN)  # nothing left to remove is fine
    assert backend.kept == {}


@pytest.mark.parametrize("backend", [fail.Keyring(), PlaintextKeyring()])
def test_a_plaintext_or_missing_keychain_is_refused(
    monkeypatch: pytest.MonkeyPatch, backend: KeyringBackend
) -> None:
    vault = use(monkeypatch, backend)
    assert "keychain" in vault.available()
    with pytest.raises(VaultError):
        vault.set(CLIENT_SECRET, "x")


def test_keychain_errors_dont_carry_the_value(monkeypatch: pytest.MonkeyPatch) -> None:
    vault = use(monkeypatch, Broken())
    for act in (lambda: vault.set(CLIENT_SECRET, "s3cret"), lambda: vault.get(CLIENT_SECRET)):
        with pytest.raises(VaultError) as caught:
            act()
        assert "s3cret" not in str(caught.value)
        assert caught.value.__cause__ is None
        assert caught.value.__suppress_context__


def test_the_memory_vault_works_like_the_real_one() -> None:
    vault = MemoryVault()
    assert vault.available() == ""
    vault.set(CLIENT_SECRET, "x")
    assert vault.get(CLIENT_SECRET) == "x"
    vault.remove(CLIENT_SECRET)
    assert vault.get(CLIENT_SECRET) is None


def test_the_config_file_still_refuses_a_youtube_secret(tmp_path: Path) -> None:
    fine = settings_from_dict({"youtube": {"client_id": "x"}}, base_dir=tmp_path)
    assert fine.youtube.client_id == "x"
    for name in ("client_secret", "refresh_token"):
        with pytest.raises(SettingsError):
            settings_from_dict({"youtube": {name: "x"}}, base_dir=tmp_path)


def test_the_app_log_never_shows_web_addresses(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, settings: Settings
) -> None:
    chatty = logging.getLogger("httpx2")
    before = chatty.level
    try:
        chatty.setLevel(logging.NOTSET)
        quiet_libraries()
        assert chatty.getEffectiveLevel() == logging.WARNING
        chatty.setLevel(logging.NOTSET)
        monkeypatch.setattr(desktop, "run", lambda s: None)
        monkeypatch.setattr(desktop, "log_file", lambda: tmp_path / "app.log")
        monkeypatch.setattr("sys.argv", ["app"])
        desktop.main()
        assert chatty.level == logging.WARNING
    finally:
        chatty.setLevel(before)
