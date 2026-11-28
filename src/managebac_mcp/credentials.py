"""Credential resolution: environment variables first, then the OS keychain."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass

from .client import Credentials, normalize_base_url
from .errors import ConfigurationError

log = logging.getLogger(__name__)

SERVICE = "managebac-mcp"
ACCOUNT_KEY = "account"

ENV_URL = ("MANAGEBAC_URL", "MANAGEBAC_SCHOOL", "MANAGEBAC_SCHOOL_CODE")
ENV_EMAIL = ("MANAGEBAC_EMAIL", "MANAGEBAC_USERNAME")
ENV_PASSWORD = ("MANAGEBAC_PASSWORD",)


@dataclass(frozen=True)
class StoredAccount:
    base_url: str
    email: str


def _env(names: tuple[str, ...]) -> str | None:
    for n in names:
        v = os.environ.get(n)
        if v and v.strip():
            return v.strip()
    return None


def _keyring():
    try:
        import keyring
    except ImportError:  # pragma: no cover
        return None
    return keyring


def keyring_available() -> bool:
    kr = _keyring()
    if kr is None:
        return False
    try:
        from keyring.backends import fail

        backend = kr.get_keyring()
    except Exception:  # noqa: BLE001
        return False
    return not isinstance(backend, fail.Keyring)


def load_stored_account() -> StoredAccount | None:
    kr = _keyring()
    if kr is None:
        return None
    try:
        raw = kr.get_password(SERVICE, ACCOUNT_KEY)
    except Exception as exc:  # noqa: BLE001
        log.debug("Keychain read failed: %s", exc)
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return StoredAccount(base_url=data["base_url"], email=data["email"])
    except (ValueError, KeyError):
        return None


def save_credentials(creds: Credentials) -> None:
    kr = _keyring()
    if kr is None:
        raise ConfigurationError("The 'keyring' package is not available.")
    try:
        kr.set_password(SERVICE, ACCOUNT_KEY, json.dumps({"base_url": creds.base_url, "email": creds.email}))
        kr.set_password(SERVICE, creds.email, creds.password)
    except Exception as exc:  # noqa: BLE001
        raise ConfigurationError(
            f"Could not write to the system keychain ({exc}). "
            "Set MANAGEBAC_URL, MANAGEBAC_EMAIL and MANAGEBAC_PASSWORD environment variables instead."
        ) from exc


def delete_credentials() -> bool:
    kr = _keyring()
    if kr is None:
        return False
    account = load_stored_account()
    removed = False
    for key in ([account.email] if account else []) + [ACCOUNT_KEY]:
        try:
            kr.delete_password(SERVICE, key)
            removed = True
        except Exception:  # noqa: BLE001
            pass
    return removed


def resolve_credentials() -> tuple[Credentials, str]:
    """Return credentials and where they came from (`env` or `keychain`)."""
    url, email, password = _env(ENV_URL), _env(ENV_EMAIL), _env(ENV_PASSWORD)
    if url and email and password:
        return Credentials(normalize_base_url(url), email, password), "env"

    account = load_stored_account()
    if account is not None:
        kr = _keyring()
        try:
            stored_pw = kr.get_password(SERVICE, account.email) if kr else None
        except Exception:  # noqa: BLE001
            stored_pw = None
        if stored_pw:
            base = normalize_base_url(url) if url else account.base_url
            return Credentials(base, email or account.email, password or stored_pw), "keychain"

    missing = [n[0] for n, v in ((ENV_URL, url), (ENV_EMAIL, email), (ENV_PASSWORD, password)) if not v]
    raise ConfigurationError(
        "ManageBac credentials are not set up. Run `managebac-mcp login` in a terminal to save them "
        "to your system keychain, or call the `managebac_setup` tool to open a secure local sign-in page. "
        f"(Alternatively set {', '.join(missing)}.)"
    )
