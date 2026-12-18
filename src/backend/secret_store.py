"""
Secret storage for the remote notifications.

Secrets (webhook URLs, the Telegram bot token, the SMTP password) never go
into the config file, a preset, an export, the log or a crash report. They
live behind the small ``SecretStore`` interface.

Two stores exist:

* ``KeyringSecretStore`` uses the operating system key store through the
  optional ``keyring`` package. It is used only when ``keyring`` can be
  imported and has a real backend. On Linux the ``SecretStorage`` backend is
  refused (see ``_REFUSED_BACKEND_MODULES``) until its origin is cleared.
* ``MemorySecretStore`` keeps the secrets in memory for the session. It is
  the fallback and says so with ``persistent = False``, so the UI can tell
  the user that the secrets are forgotten when the app closes.

``get_secret_store()`` picks one. ``keyring`` is not a dependency of the app.
"""

from __future__ import annotations

import importlib
from abc import ABC, abstractmethod

from ..utils.logger import get_logger

logger = get_logger()

SERVICE_NAME = "YT-DLP Studio"

# keyring backends that must not be used: the origin of SecretStorage is not
# cleared yet (see the origin check in the task notes).
_REFUSED_BACKEND_MODULES = ("keyring.backends.SecretService", "keyring.backends.libsecret", "keyring.backends.kwallet")


class SecretStore(ABC):
    """Store for small secret strings, addressed by a key such as "smtp_password"."""

    #: True when the secrets survive an app restart.
    persistent: bool = False

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this store can keep secrets."""

    @abstractmethod
    def get(self, key: str) -> str:
        """Return the secret, or "" when there is none. Never raises."""

    @abstractmethod
    def set(self, key: str, value: str) -> bool:
        """Save the secret. An empty value deletes it. Return True on success. Never raises."""

    @abstractmethod
    def delete(self, key: str) -> None:
        """Remove the secret if it exists. Never raises."""


class MemorySecretStore(SecretStore):
    """Keeps secrets in memory for the session only. Nothing touches the disk."""

    persistent = False

    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def is_available(self) -> bool:
        """The key store is "not available": secrets last for this session only."""
        return False

    def get(self, key: str) -> str:
        return self._values.get(key, "")

    def set(self, key: str, value: str) -> bool:
        if value:
            self._values[key] = value
        else:
            self._values.pop(key, None)
        return True

    def delete(self, key: str) -> None:
        self._values.pop(key, None)


def _load_keyring():
    """Import ``keyring`` if it is installed, else return None."""
    try:
        return importlib.import_module("keyring")
    except ImportError:
        return None


class KeyringSecretStore(SecretStore):
    """Secrets in the operating system key store, through the ``keyring`` package."""

    persistent = True

    def __init__(self, keyring_module=None) -> None:
        self._keyring = keyring_module if keyring_module is not None else _load_keyring()
        self._usable: bool | None = None

    def is_available(self) -> bool:
        if self._usable is None:
            self._usable = self._check_backend()
        return self._usable

    def _check_backend(self) -> bool:
        if self._keyring is None:
            return False
        try:
            backend = self._keyring.get_keyring()
        except Exception as error:
            logger.warning(f"Key store not usable: {type(error).__name__}")
            return False
        module = type(backend).__module__ or ""
        name = type(backend).__name__
        if module.startswith(_REFUSED_BACKEND_MODULES) or module.startswith("keyring.backends.fail") or name == "fail":
            logger.info("No usable key store backend; secrets stay in memory")
            return False
        # Chainer and null backends with no real child are also unusable.
        priority = getattr(backend, "priority", 1)
        try:
            if float(priority) <= 0:
                return False
        except (TypeError, ValueError):
            return False
        return True

    def get(self, key: str) -> str:
        if not self.is_available():
            return ""
        try:
            return self._keyring.get_password(SERVICE_NAME, key) or ""
        except Exception as error:
            logger.warning(f"Could not read a secret from the key store: {type(error).__name__}")
            return ""

    def set(self, key: str, value: str) -> bool:
        if not value:
            self.delete(key)
            return True
        if not self.is_available():
            return False
        try:
            self._keyring.set_password(SERVICE_NAME, key, value)
        except Exception as error:
            logger.warning(f"Could not save a secret in the key store: {type(error).__name__}")
            return False
        return True

    def delete(self, key: str) -> None:
        if not self.is_available():
            return
        try:
            self._keyring.delete_password(SERVICE_NAME, key)
        except Exception as error:
            # "Not found" is normal here; keep the log short.
            logger.debug(f"Key store delete skipped: {type(error).__name__}")


class FallbackSecretStore(SecretStore):
    """Use the key store when it works, else memory. One object for the app."""

    def __init__(self, primary: SecretStore, fallback: SecretStore) -> None:
        self._primary = primary
        self._fallback = fallback

    @property
    def persistent(self) -> bool:  # type: ignore[override]
        return self._primary.is_available()

    def is_available(self) -> bool:
        return self._primary.is_available()

    def _active(self) -> SecretStore:
        return self._primary if self._primary.is_available() else self._fallback

    def get(self, key: str) -> str:
        return self._active().get(key)

    def set(self, key: str, value: str) -> bool:
        return self._active().set(key, value)

    def delete(self, key: str) -> None:
        self._primary.delete(key)
        self._fallback.delete(key)


_store: SecretStore | None = None


def get_secret_store() -> SecretStore:
    """Return the app-wide secret store (key store if usable, else memory)."""
    global _store
    if _store is None:
        _store = FallbackSecretStore(KeyringSecretStore(), MemorySecretStore())
    return _store


def set_secret_store(store: SecretStore | None) -> None:
    """Replace the app-wide store (tests). None resets to the default."""
    global _store
    _store = store
