"""
Secret storage for the remote notifications.

Secrets (webhook URLs, the bot token, the SMTP password) never go into the
config file, a preset, an export, the log or a crash report. They live behind
the small ``SecretStore`` interface. No third-party package is used.

Stores:

* ``WindowsCredentialStore``: Windows Credential Manager, through ``ctypes``
  and ``advapi32`` (CredWriteW, CredReadW, CredDeleteW, CredFree).
* ``SecretToolStore``: the ``secret-tool`` command (libsecret) on Linux. The
  secret goes to its standard input, never to the command line.
* ``MemorySecretStore``: the fallback. Secrets last for the session only, and
  ``is_available()`` is False so the UI can say so.

``get_secret_store()`` picks the first one that works.
"""

from __future__ import annotations

import ctypes
import shutil
import subprocess
import sys
from abc import ABC, abstractmethod
from ctypes import wintypes

from ..utils.logger import get_logger

logger = get_logger()

SERVICE_NAME = "YT-DLP Studio"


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


# ---------------------------------------------------------------- Windows

_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168
_MAX_BLOB_BYTES = 5 * 512  # CRED_MAX_CREDENTIAL_BLOB_SIZE


def _target_name(key: str) -> str:
    return f"{SERVICE_NAME}/{key}"


class _CREDENTIALW(ctypes.Structure):
    _fields_ = (
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    )


def _load_advapi32():
    """Return the real advapi32 on Windows, else None."""
    if sys.platform != "win32":
        return None
    try:
        lib = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
        lib.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
        lib.CredWriteW.restype = wintypes.BOOL
        lib.CredReadW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
        ]
        lib.CredReadW.restype = wintypes.BOOL
        lib.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        lib.CredDeleteW.restype = wintypes.BOOL
        lib.CredFree.argtypes = [ctypes.c_void_p]
        lib.CredFree.restype = None
        return lib
    except (OSError, AttributeError):
        return None


class WindowsCredentialStore(SecretStore):
    """Windows Credential Manager (generic credentials, kept for this machine)."""

    persistent = True

    def __init__(self, advapi32=None, get_last_error=None) -> None:
        self._api = advapi32 if advapi32 is not None else _load_advapi32()
        self._get_last_error = get_last_error or getattr(ctypes, "get_last_error", lambda: 0)

    def is_available(self) -> bool:
        return self._api is not None

    def get(self, key: str) -> str:
        if self._api is None:
            return ""
        pointer = ctypes.POINTER(_CREDENTIALW)()
        try:
            ok = self._api.CredReadW(_target_name(key), _CRED_TYPE_GENERIC, 0, ctypes.byref(pointer))
            if not ok:
                if self._get_last_error() != _ERROR_NOT_FOUND:
                    logger.warning("Could not read a secret from Credential Manager")
                return ""
            try:
                cred = pointer.contents
                blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
                return blob.decode("utf-16-le")
            finally:
                self._api.CredFree(pointer)
        except Exception as error:
            logger.warning(f"Could not read a secret from Credential Manager: {type(error).__name__}")
            return ""

    def set(self, key: str, value: str) -> bool:
        if not value:
            self.delete(key)
            return True
        if self._api is None:
            return False
        blob = value.encode("utf-16-le")
        if len(blob) > _MAX_BLOB_BYTES:
            logger.warning("A secret is too long for Credential Manager")
            return False
        try:
            buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
            cred = _CREDENTIALW()
            cred.Type = _CRED_TYPE_GENERIC
            cred.TargetName = _target_name(key)
            cred.CredentialBlobSize = len(blob)
            cred.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
            cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
            cred.UserName = SERVICE_NAME
            if not self._api.CredWriteW(ctypes.byref(cred), 0):
                logger.warning("Could not save a secret in Credential Manager")
                return False
        except Exception as error:
            logger.warning(f"Could not save a secret in Credential Manager: {type(error).__name__}")
            return False
        return True

    def delete(self, key: str) -> None:
        if self._api is None:
            return
        try:
            self._api.CredDeleteW(_target_name(key), _CRED_TYPE_GENERIC, 0)  # "not found" is fine
        except Exception as error:
            logger.debug(f"Credential Manager delete skipped: {type(error).__name__}")


# ---------------------------------------------------------------- Linux

SECRET_TOOL_TIMEOUT_S = 5


class SecretToolStore(SecretStore):
    """libsecret through the ``secret-tool`` command. Secrets go through stdin only."""

    persistent = True

    def __init__(self, path: str | None = None, runner=None) -> None:
        self._path = path if path is not None else shutil.which("secret-tool")
        self._run = runner or subprocess.run
        self._usable: bool | None = None

    def _call(self, args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess | None:
        """Run secret-tool with an argument list (no shell). None on timeout or error."""
        try:
            return self._run(  # noqa: S603 - fixed binary, argument list, no shell
                [self._path, *args],
                input=stdin.encode("utf-8") if stdin is not None else None,
                stdin=None if stdin is not None else subprocess.DEVNULL,
                capture_output=True,
                timeout=SECRET_TOOL_TIMEOUT_S,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError, subprocess.SubprocessError, ValueError) as error:
            logger.warning(f"secret-tool failed: {type(error).__name__}")
            return None

    def is_available(self) -> bool:
        if self._usable is None:
            self._usable = False
            if self._path:
                # A lookup of a name that does not exist: exit code 1 with no output
                # means the key store works; a missing service gives another error.
                result = self._call(["lookup", "application", "yt-dlp-studio", "name", "_probe"])
                self._usable = result is not None and result.returncode in (0, 1) and not result.stderr
        return self._usable

    def get(self, key: str) -> str:
        if not self.is_available():
            return ""
        result = self._call(["lookup", "application", "yt-dlp-studio", "name", key])
        if result is None or result.returncode != 0:
            return ""
        return result.stdout.decode("utf-8", errors="replace")

    def set(self, key: str, value: str) -> bool:
        if not value:
            self.delete(key)
            return True
        if not self.is_available():
            return False
        label = f"{SERVICE_NAME} {key}"
        result = self._call(["store", f"--label={label}", "application", "yt-dlp-studio", "name", key], stdin=value)
        return result is not None and result.returncode == 0

    def delete(self, key: str) -> None:
        if not self.is_available():
            return
        self._call(["clear", "application", "yt-dlp-studio", "name", key])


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
        primary: SecretStore = WindowsCredentialStore() if sys.platform == "win32" else SecretToolStore()
        _store = FallbackSecretStore(primary, MemorySecretStore())
    return _store


def set_secret_store(store: SecretStore | None) -> None:
    """Replace the app-wide store (tests). None resets to the default."""
    global _store
    _store = store
