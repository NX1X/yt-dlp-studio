"""Tests for the secret stores. ctypes and subprocess are faked: nothing touches a real key store."""

import ctypes
import subprocess
import sys

import pytest

from src.backend import secret_store as ss
from src.backend.secret_store import (
    FallbackSecretStore,
    MemorySecretStore,
    SecretToolStore,
    WindowsCredentialStore,
)

# ------------------------------------------------------------ Windows


class FakeAdvapi32:
    """A stand-in for advapi32 that keeps credentials in a dict."""

    def __init__(self):
        self.items = {}
        self.written = []  # (target, type, persist, blob size)
        self.freed = 0
        self.last_error = 0
        self.fail_write = False
        self.allocated = []

    def CredWriteW(self, ref, flags):  # noqa: N802
        cred = ref._obj
        if self.fail_write:
            return 0
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        self.items[cred.TargetName] = blob
        self.written.append((cred.TargetName, cred.Type, cred.Persist, cred.CredentialBlobSize))
        return 1

    def CredReadW(self, target, cred_type, flags, ref):  # noqa: N802
        if target not in self.items:
            self.last_error = 1168
            return 0
        blob = self.items[target]
        buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = ss._CREDENTIALW()
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
        self.allocated.append((buffer, cred))
        ref._obj.contents = cred
        return 1

    def CredDeleteW(self, target, cred_type, flags):  # noqa: N802
        if target not in self.items:
            self.last_error = 1168
            return 0
        del self.items[target]
        return 1

    def CredFree(self, pointer):  # noqa: N802
        self.freed += 1


@pytest.fixture
def api():
    return FakeAdvapi32()


@pytest.fixture
def win(api):
    return WindowsCredentialStore(api, get_last_error=lambda: api.last_error)


class TestWindowsCredentialStore:
    def test_round_trip_with_utf16_blob_and_generic_local_machine(self, win, api):
        assert win.is_available()
        assert win.persistent
        assert win.set("smtp_password", "pässwörd-שלום") is True
        target, cred_type, persist, size = api.written[0]
        assert target == "YT-DLP Studio/smtp_password"
        assert cred_type == 1  # CRED_TYPE_GENERIC
        assert persist == 2  # CRED_PERSIST_LOCAL_MACHINE
        assert api.items[target] == "pässwörd-שלום".encode("utf-16-le")
        assert size == len(api.items[target])
        assert win.get("smtp_password") == "pässwörd-שלום"
        assert api.freed == 1

    def test_not_found_is_an_empty_string_without_a_warning(self, win, caplog):
        assert win.get("nothing") == ""
        assert "Could not read" not in caplog.text

    def test_delete_and_delete_missing(self, win, api):
        win.set("a", "b")
        win.delete("a")
        win.delete("a")  # not found is fine
        assert api.items == {}
        assert win.get("a") == ""

    def test_empty_value_deletes(self, win, api):
        win.set("a", "b")
        assert win.set("a", "") is True
        assert api.items == {}

    def test_write_failure_returns_false(self, win, api):
        api.fail_write = True
        assert win.set("a", "b") is False

    def test_too_long_secret_is_refused(self, win, api):
        assert win.set("a", "x" * 3000) is False
        assert api.items == {}

    def test_other_read_error_logs_one_warning_and_returns_empty(self, win, api, caplog):
        def failing_read(*_args):
            api.last_error = 5
            return 0

        api.CredReadW = failing_read
        assert win.get("a") == ""
        assert "Could not read" in caplog.text

    def test_errors_never_raise(self, api):
        def boom(*_args):
            raise OSError("x")

        api.CredWriteW = boom
        api.CredReadW = boom
        store = WindowsCredentialStore(api, get_last_error=lambda: 0)
        assert store.set("a", "b") is False
        assert store.get("a") == ""

    def test_not_available_without_the_library(self, monkeypatch):
        monkeypatch.setattr(ss, "_load_advapi32", lambda: None)
        store = WindowsCredentialStore()
        assert store.is_available() is False
        assert store.get("a") == ""
        assert store.set("a", "b") is False
        store.delete("a")

    def test_loader_returns_none_off_windows(self):
        if sys.platform != "win32":
            assert ss._load_advapi32() is None


# ------------------------------------------------------------ Linux


class FakeRunner:
    """Fake subprocess.run for secret-tool."""

    def __init__(self):
        self.calls = []
        self.items = {}
        self.probe_stderr = b""
        self.raise_error = None

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.raise_error is not None:
            raise self.raise_error
        action = argv[1]
        name = argv[-1]
        if action == "lookup":
            if name in self.items:
                return subprocess.CompletedProcess(argv, 0, self.items[name].encode(), b"")
            return subprocess.CompletedProcess(argv, 1, b"", self.probe_stderr)
        if action == "store":
            self.items[name] = kwargs["input"].decode()
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        if action == "clear":
            self.items.pop(name, None)
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        raise AssertionError(argv)


@pytest.fixture
def runner():
    return FakeRunner()


@pytest.fixture
def tool(runner):
    return SecretToolStore("/usr/bin/secret-tool", runner)


class TestSecretToolStore:
    def test_round_trip(self, tool):
        assert tool.is_available()
        assert tool.persistent
        assert tool.set("bot", "tok-123") is True
        assert tool.get("bot") == "tok-123"
        tool.delete("bot")
        assert tool.get("bot") == ""

    def test_secret_is_never_in_argv_and_goes_through_stdin(self, tool, runner):
        tool.set("bot", "SECRET-VALUE-XYZ")
        argv, kwargs = next((a, k) for a, k in runner.calls if a[1] == "store")
        assert not any("SECRET-VALUE-XYZ" in part for part in argv)
        assert kwargs["input"] == b"SECRET-VALUE-XYZ"
        assert argv == [
            "/usr/bin/secret-tool",
            "store",
            "--label=YT-DLP Studio bot",
            "application",
            "yt-dlp-studio",
            "name",
            "bot",
        ]

    def test_no_shell_and_every_call_has_a_timeout(self, tool, runner):
        tool.set("a", "b")
        tool.get("a")
        tool.delete("a")
        assert runner.calls
        for argv, kwargs in runner.calls:
            assert isinstance(argv, list)
            assert kwargs["timeout"] == ss.SECRET_TOOL_TIMEOUT_S
            assert not kwargs.get("shell")

    def test_not_found_is_empty(self, tool):
        assert tool.get("missing") == ""

    def test_empty_value_clears(self, tool, runner):
        tool.set("a", "b")
        assert tool.set("a", "") is True
        assert runner.items == {}

    def test_timeout_makes_the_store_unavailable(self, runner):
        runner.raise_error = subprocess.TimeoutExpired("secret-tool", 5)
        store = SecretToolStore("/usr/bin/secret-tool", runner)
        assert store.is_available() is False
        assert store.get("a") == ""
        assert store.set("a", "b") is False

    def test_timeout_during_use_never_raises(self, tool, runner):
        assert tool.is_available()
        runner.raise_error = subprocess.TimeoutExpired("secret-tool", 5)
        assert tool.get("a") == ""
        assert tool.set("a", "b") is False
        tool.delete("a")

    def test_probe_error_output_means_unavailable(self, runner):
        runner.probe_stderr = b"secret-tool: Cannot autolaunch D-Bus"
        assert SecretToolStore("/usr/bin/secret-tool", runner).is_available() is False

    def test_missing_binary_is_unavailable_without_running_anything(self, runner):
        store = SecretToolStore("", runner)
        assert store.is_available() is False
        assert runner.calls == []

    def test_which_is_used_when_no_path_is_given(self, monkeypatch):
        monkeypatch.setattr(ss.shutil, "which", lambda name: None)
        assert SecretToolStore().is_available() is False


# ------------------------------------------------------------ fallback


class TestFallback:
    def test_uses_memory_when_the_primary_is_unavailable(self):
        store = FallbackSecretStore(SecretToolStore("", FakeRunner()), MemorySecretStore())
        assert store.is_available() is False
        assert store.persistent is False
        assert store.set("k", "v") is True
        assert store.get("k") == "v"

    def test_uses_the_primary_when_it_works(self, runner):
        primary = SecretToolStore("/usr/bin/secret-tool", runner)
        memory = MemorySecretStore()
        store = FallbackSecretStore(primary, memory)
        assert store.persistent is True
        store.set("k", "v")
        assert runner.items == {"k": "v"}
        assert memory.get("k") == ""
        store.delete("k")
        assert runner.items == {}

    def test_default_store_without_secret_tool_is_memory_only(self, monkeypatch):
        monkeypatch.setattr(ss, "_store", None)
        monkeypatch.setattr(ss.shutil, "which", lambda name: None)
        monkeypatch.setattr(ss, "_load_advapi32", lambda: None)
        store = ss.get_secret_store()
        assert isinstance(store, FallbackSecretStore)
        assert store.is_available() is False
        assert store.persistent is False
        ss.set_secret_store(None)
