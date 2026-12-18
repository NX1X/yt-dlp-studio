"""Tests for the remote notifications. Offline: no real message is ever sent."""

import json
import logging
import smtplib
import socket
import ssl
import sys
import types
import urllib.error
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication

from src.backend import remote_notifier as rn
from src.backend.config_manager import ConfigManager
from src.backend.secret_store import (
    FallbackSecretStore,
    KeyringSecretStore,
    MemorySecretStore,
    set_secret_store,
)
from src.models.app_config import AppConfig

SECRET_URL = "https://hooks.example.net/services/T000/B000/SECRETPART123"
SECRET_TOKEN = "123456:ABCdefGHIjklMNOpqrSTUvwxYZ_example"
SECRET_PASSWORD = "correct-horse-battery"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _memory_store():
    set_secret_store(MemorySecretStore())
    yield
    set_secret_store(None)


def _message():
    return rn.NotifyMessage(
        title="YT-DLP Studio: Download Complete",
        body="Title: Clip\nSite: youtube.com\nStatus: Completed\nFile: clip.mp4",
        event="finished",
        site="youtube.com",
        status="Completed",
        name="Clip",
    )


def _settings(**kwargs):
    base = {
        "secrets": {
            rn.SECRET_DISCORD_URL: SECRET_URL,
            rn.SECRET_SLACK_URL: SECRET_URL,
            rn.SECRET_TELEGRAM_TOKEN: SECRET_TOKEN,
            rn.SECRET_SMTP_PASSWORD: SECRET_PASSWORD,
            rn.SECRET_WEBHOOK_URL: "https://ntfy.example.net/topic-1",
        },
        "telegram_chat_id": "12345",
        "smtp_host": "smtp.example.net",
        "smtp_port": 587,
        "smtp_user": "me",
        "smtp_from": "me@example.net",
        "smtp_to": "you@example.net",
    }
    base.update(kwargs)
    return rn.RemoteSettings(**base)


class _Response:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        return b"ok"


def _capture_post(monkeypatch, response=None, error=None):
    """Patch the opener. Returns a list that collects the sent requests and timeouts."""
    seen = []

    class _Opener:
        def open(self, request, timeout=None):
            seen.append((request, timeout))
            if error is not None:
                raise error
            return response or _Response()

    monkeypatch.setattr(rn, "_opener", lambda: _Opener())
    return seen


class TestPayloads:
    def test_discord_content(self, monkeypatch):
        seen = _capture_post(monkeypatch)
        assert rn.send_discord(_message(), _settings()) == ""
        request, timeout = seen[0]
        assert request.full_url == SECRET_URL
        assert request.get_header("Content-type") == "application/json"
        assert json.loads(request.data) == {"content": _message().text}
        assert timeout == rn.SEND_TIMEOUT_S == 10

    def test_discord_text_is_cut_to_2000(self, monkeypatch):
        seen = _capture_post(monkeypatch)
        long = rn.NotifyMessage(title="t", body="x" * 5000)
        rn.send_discord(long, _settings())
        assert len(json.loads(seen[0][0].data)["content"]) == 2000

    def test_slack_text(self, monkeypatch):
        seen = _capture_post(monkeypatch)
        assert rn.send_slack(_message(), _settings()) == ""
        assert json.loads(seen[0][0].data) == {"text": _message().text}

    def test_telegram_send_message(self, monkeypatch):
        seen = _capture_post(monkeypatch)
        assert rn.send_telegram(_message(), _settings()) == ""
        request = seen[0][0]
        assert request.full_url == f"https://api.telegram.org/bot{SECRET_TOKEN}/sendMessage"
        assert json.loads(request.data) == {"chat_id": "12345", "text": _message().text}

    def test_telegram_needs_token_and_chat(self):
        settings = _settings(telegram_chat_id="")
        assert rn.send_telegram(_message(), settings) == rn.ERR_NOT_CONFIGURED

    def test_telegram_bad_token_shape(self):
        settings = _settings()
        settings.secrets[rn.SECRET_TELEGRAM_TOKEN] = "not a token"
        assert rn.send_telegram(_message(), settings) == rn.ERR_BAD_ADDRESS

    def test_generic_json(self, monkeypatch):
        seen = _capture_post(monkeypatch)
        assert rn.send_webhook(_message(), _settings()) == ""
        body = json.loads(seen[0][0].data)
        assert body["title"] == _message().title
        assert body["site"] == "youtube.com"
        assert body["status"] == "Completed"
        assert body["name"] == "Clip"
        assert body["event"] == "finished"
        assert body["message"] == _message().body

    def test_generic_plain_text(self, monkeypatch):
        seen = _capture_post(monkeypatch)
        assert rn.send_webhook(_message(), _settings(webhook_format="text")) == ""
        request = seen[0][0]
        assert request.data == _message().text.encode("utf-8")
        assert request.get_header("Content-type").startswith("text/plain")

    def test_hebrew_text_is_utf8(self, monkeypatch):
        seen = _capture_post(monkeypatch)
        rn.send_slack(rn.NotifyMessage(title="הורדה", body="נכשל"), _settings())
        assert "הורדה" in seen[0][0].data.decode("utf-8")


class TestUrlRules:
    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("https://hooks.example.net/x", ""),
            ("https://hooks.example.net:8443/x", ""),
            ("http://hooks.example.net/x", rn.ERR_HTTPS_ONLY),
            ("ftp://hooks.example.net/x", rn.ERR_HTTPS_ONLY),
            ("", rn.ERR_NOT_CONFIGURED),
            ("https://", rn.ERR_BAD_ADDRESS),
            ("https://user:pw@hooks.example.net/x", rn.ERR_BAD_ADDRESS),
            ("https://hooks.example.net/a b", rn.ERR_BAD_ADDRESS),
            ("https://hooks.example.net:99999/x", rn.ERR_BAD_ADDRESS),
            ("https://" + "a" * 2100, rn.ERR_BAD_ADDRESS),
        ],
    )
    def test_validate(self, url, expected):
        assert rn.validate_https_url(url) == expected

    def test_http_url_is_never_opened(self, monkeypatch):
        seen = _capture_post(monkeypatch)
        settings = _settings()
        settings.secrets[rn.SECRET_DISCORD_URL] = "http://hooks.example.net/x"
        assert rn.send_discord(_message(), settings) == rn.ERR_HTTPS_ONLY
        assert seen == []

    def test_redirect_is_refused(self):
        handler = rn._NoRedirect()
        assert handler.redirect_request(MagicMock(), None, 302, "Found", {}, "https://other.example/x") is None

    def test_opener_has_no_redirect_and_uses_https_context(self):
        opener = rn._opener()
        names = {type(h).__name__ for h in opener.handlers}
        assert "_NoRedirect" in names
        assert "HTTPRedirectHandler" not in names
        assert "HTTPSHandler" in names


class TestErrorCodes:
    @pytest.mark.parametrize(
        ("error", "code"),
        [
            (TimeoutError(), rn.ERR_TIMEOUT),
            (TimeoutError(), rn.ERR_TIMEOUT),
            (urllib.error.URLError(TimeoutError()), rn.ERR_TIMEOUT),
            (urllib.error.URLError(ssl.SSLError("bad")), rn.ERR_TLS),
            (urllib.error.URLError(ConnectionRefusedError()), rn.ERR_NETWORK),
            (urllib.error.HTTPError("https://x.example", 401, "no", {}, None), rn.ERR_AUTH),
            (urllib.error.HTTPError("https://x.example", 302, "moved", {}, None), rn.ERR_REJECTED),
            (urllib.error.HTTPError("https://x.example", 500, "err", {}, None), rn.ERR_REJECTED),
        ],
    )
    def test_post_maps_errors(self, monkeypatch, error, code):
        _capture_post(monkeypatch, error=error)
        assert rn._post("https://hooks.example.net/x", b"{}", "application/json") == code

    def test_non_2xx_status_is_rejected(self, monkeypatch):
        response = _Response()
        response.status = 500
        _capture_post(monkeypatch, response=response)
        assert rn._post("https://hooks.example.net/x", b"{}", "application/json") == rn.ERR_REJECTED

    def test_real_timeout_with_a_silent_server(self):
        """A server that accepts and stays silent ends in a timeout, fast."""
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        try:
            # https to a server that does not speak TLS: timeout or TLS error, never a hang
            code = rn._post(f"https://127.0.0.1:{port}/x", b"{}", "application/json", timeout=0.5)
        finally:
            server.close()
        assert code in (rn.ERR_TIMEOUT, rn.ERR_TLS, rn.ERR_NETWORK)


class TestEmail:
    def _fake_smtp(self, monkeypatch, ssl_mode=False):
        smtp = MagicMock()
        smtp.__enter__.return_value = smtp
        factory = MagicMock(return_value=smtp)
        monkeypatch.setattr(smtplib, "SMTP_SSL" if ssl_mode else "SMTP", factory)
        return factory, smtp

    def test_starttls_login_and_message(self, monkeypatch):
        factory, smtp = self._fake_smtp(monkeypatch)
        assert rn.send_email(_message(), _settings()) == ""
        args, kwargs = factory.call_args
        assert args == ("smtp.example.net", 587)
        assert kwargs["timeout"] == 10
        smtp.starttls.assert_called_once()
        context = smtp.starttls.call_args.kwargs["context"]
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True
        smtp.login.assert_called_once_with("me", SECRET_PASSWORD)
        sent = smtp.send_message.call_args.args[0]
        assert sent["From"] == "me@example.net"
        assert sent["To"] == "you@example.net"
        assert sent["Subject"] == _message().title
        assert "clip.mp4" in sent.get_content()

    def test_ssl_mode_uses_checked_context(self, monkeypatch):
        factory, smtp = self._fake_smtp(monkeypatch, ssl_mode=True)
        assert rn.send_email(_message(), _settings(smtp_security="ssl", smtp_port=465)) == ""
        assert factory.call_args.args == ("smtp.example.net", 465)
        context = factory.call_args.kwargs["context"]
        assert context.verify_mode == ssl.CERT_REQUIRED
        smtp.starttls.assert_not_called()

    def test_no_login_without_user(self, monkeypatch):
        _factory, smtp = self._fake_smtp(monkeypatch)
        assert rn.send_email(_message(), _settings(smtp_user="")) == ""
        smtp.login.assert_not_called()

    @pytest.mark.parametrize(
        ("exc", "code"),
        [
            (smtplib.SMTPAuthenticationError(535, b"no"), rn.ERR_AUTH),
            (ssl.SSLCertVerificationError("bad cert"), rn.ERR_TLS),
            (TimeoutError(), rn.ERR_TIMEOUT),
            (smtplib.SMTPRecipientsRefused({}), rn.ERR_REJECTED),
            (ConnectionRefusedError(), rn.ERR_NETWORK),
        ],
    )
    def test_error_codes(self, monkeypatch, exc, code):
        factory, _smtp = self._fake_smtp(monkeypatch)
        factory.side_effect = exc
        assert rn.send_email(_message(), _settings()) == code

    def test_missing_fields(self):
        assert rn.send_email(_message(), _settings(smtp_host="")) == rn.ERR_NOT_CONFIGURED

    def test_header_injection_is_refused(self):
        assert rn.send_email(_message(), _settings(smtp_to="a@example.net\r\nBcc: x@example.net")) == rn.ERR_BAD_ADDRESS

    def test_subject_has_no_line_break(self, monkeypatch):
        _factory, smtp = self._fake_smtp(monkeypatch)
        message = rn.NotifyMessage(title="a\r\nBcc: x@example.net", body="b")
        rn.send_email(message, _settings())
        assert "\n" not in smtp.send_message.call_args.args[0]["Subject"]


class TestSendToChannel:
    def test_never_raises(self, monkeypatch, caplog):
        def boom(*_a, **_k):
            raise RuntimeError(f"leaked {SECRET_URL}")

        monkeypatch.setitem(rn._SENDERS, rn.CHANNEL_DISCORD, boom)
        caplog.set_level(logging.DEBUG, logger="YT-DLP Studio")
        result = rn.send_to_channel(rn.CHANNEL_DISCORD, _message(), _settings())
        assert result.ok is False
        assert result.error == rn.ERR_INTERNAL
        assert "SECRETPART123" not in caplog.text

    def test_unknown_channel(self):
        assert rn.send_to_channel("nope", _message(), _settings()).ok is False

    def test_failure_logs_one_short_warning_without_secrets(self, monkeypatch, caplog):
        _capture_post(monkeypatch, error=urllib.error.URLError(f"cannot reach {SECRET_URL} {SECRET_TOKEN}"))
        caplog.set_level(logging.DEBUG, logger="YT-DLP Studio")
        for channel in (rn.CHANNEL_DISCORD, rn.CHANNEL_SLACK, rn.CHANNEL_TELEGRAM, rn.CHANNEL_WEBHOOK):
            assert rn.send_to_channel(channel, _message(), _settings()).ok is False
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 4
        for secret in (SECRET_URL, "SECRETPART123", SECRET_TOKEN, "ABCdefGHI", "ntfy.example.net", SECRET_PASSWORD):
            assert secret not in caplog.text

    def test_success_log_has_no_secret(self, monkeypatch, caplog):
        _capture_post(monkeypatch)
        caplog.set_level(logging.DEBUG, logger="YT-DLP Studio")
        assert rn.send_to_channel(rn.CHANNEL_TELEGRAM, _message(), _settings()).ok is True
        assert SECRET_TOKEN not in caplog.text

    def test_redact_helper(self):
        assert rn.redact(f"x {SECRET_URL} y", [SECRET_URL, ""]) == "x [REDACTED] y"


class TestBuildMessage:
    def test_finished_has_title_site_status_file(self):
        message = rn.build_message(rn.EVENT_FINISHED, "Clip", "youtube.com", "clip.mp4")
        assert "Clip" in message.body
        assert "youtube.com" in message.body
        assert "clip.mp4" in message.body
        assert message.event == "finished"

    def test_failed_has_reason(self):
        message = rn.build_message(rn.EVENT_FAILED, "Clip", "youtube.com", "Video unavailable")
        assert "Video unavailable" in message.body
        assert message.event == "failed"

    def test_reason_is_cut(self):
        message = rn.build_message(rn.EVENT_FAILED, "Clip", "", "x" * 1000)
        assert len(message.body) < 500

    def test_hebrew_message(self):
        from src.utils.translations import get_translation_manager

        manager = get_translation_manager()
        old = manager.get_language()
        manager.set_language("he")
        try:
            message = rn.build_message(rn.EVENT_FAILED, "Clip", "youtube.com", "x")
            assert "נכשל" in message.text
        finally:
            manager.set_language(old)


class TestSettingsAndConfig:
    def test_config_file_holds_no_secret(self, tmp_path):
        manager = ConfigManager(tmp_path / "config.json")
        config = manager.load_config()
        store = MemorySecretStore()
        for key in rn.ALL_SECRET_KEYS:
            store.set(key, "SECRETVALUE-" + key)
        manager.update_config(
            remote_notify_channels=["discord", "telegram", "email"],
            telegram_chat_id="12345",
            smtp_host="smtp.example.net",
            smtp_user="me",
        )
        text = (tmp_path / "config.json").read_text(encoding="utf-8")
        assert "SECRETVALUE" not in text
        assert "smtp_password" not in text
        assert "12345" in text
        assert config.remote_notify_channels == ["discord", "telegram", "email"]

    def test_config_has_no_secret_fields(self):
        names = set(AppConfig(output_directory="x").to_dict())
        assert not {n for n in names if "password" in n or "token" in n or "webhook_url" in n}

    def test_old_config_loads_with_defaults(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"output_directory": str(tmp_path)}), encoding="utf-8")
        config = ConfigManager(path).load_config()
        assert config.remote_notify_channels == []
        assert config.smtp_port == 587

    def test_from_config_reads_secrets_from_store_and_drops_bad_channels(self):
        store = MemorySecretStore()
        store.set(rn.SECRET_WEBHOOK_URL, "https://ntfy.example.net/t")
        config = AppConfig(output_directory="x", remote_notify_channels=["webhook", "bogus"], smtp_port="oops")
        settings = rn.RemoteSettings.from_config(config, store)
        assert settings.channels == ["webhook"]
        assert settings.smtp_port == 587
        assert settings.secrets[rn.SECRET_WEBHOOK_URL] == "https://ntfy.example.net/t"


class TestSecretStore:
    def test_memory_store(self):
        store = MemorySecretStore()
        assert store.is_available() is False
        assert store.persistent is False
        assert store.set("a", "b") is True
        assert store.get("a") == "b"
        store.set("a", "")
        assert store.get("a") == ""
        store.set("c", "d")
        store.delete("c")
        store.delete("missing")
        assert store.get("c") == ""

    def test_keyring_missing_gives_unavailable(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "keyring", None)
        store = KeyringSecretStore()
        assert store.is_available() is False
        assert store.get("a") == ""
        assert store.set("a", "b") is False

    def _fake_keyring(self, backend_module="keyring.backends.Windows", priority=5):
        data = {}
        backend_cls = type("WinBackend", (), {"priority": priority, "__module__": backend_module})
        module = types.SimpleNamespace(
            get_keyring=lambda: backend_cls(),
            get_password=lambda s, k: data.get((s, k)),
            set_password=lambda s, k, v: data.__setitem__((s, k), v),
            delete_password=lambda s, k: data.pop((s, k)),
        )
        return module, data

    def test_keyring_store_with_a_fake_module(self):
        module, data = self._fake_keyring()
        store = KeyringSecretStore(module)
        assert store.is_available() is True
        assert store.persistent is True
        assert store.set("k", "v") is True
        assert store.get("k") == "v"
        assert list(data) == [("YT-DLP Studio", "k")]
        store.delete("k")
        store.delete("k")  # a second delete does not raise
        assert store.get("k") == ""

    def test_secret_service_backend_is_refused(self):
        module, _ = self._fake_keyring(backend_module="keyring.backends.SecretService")
        assert KeyringSecretStore(module).is_available() is False

    def test_fail_backend_is_refused(self):
        module, _ = self._fake_keyring(backend_module="keyring.backends.fail", priority=0)
        assert KeyringSecretStore(module).is_available() is False

    def test_keyring_errors_do_not_raise(self):
        module, _ = self._fake_keyring()
        module.get_password = MagicMock(side_effect=RuntimeError("locked"))
        module.set_password = MagicMock(side_effect=RuntimeError("locked"))
        store = KeyringSecretStore(module)
        assert store.get("k") == ""
        assert store.set("k", "v") is False

    def test_fallback_uses_memory_when_keyring_is_not_available(self):
        store = FallbackSecretStore(
            KeyringSecretStore(types.SimpleNamespace(get_keyring=MagicMock(side_effect=OSError))), MemorySecretStore()
        )
        assert store.persistent is False
        store.set("k", "v")
        assert store.get("k") == "v"


class TestNotifier:
    def _notifier(self, qapp, **config):
        values = {"output_directory": "x", "remote_notify_channels": ["discord"]}
        values.update(config)
        return rn.RemoteNotifier(lambda: AppConfig(**values), MemorySecretStore())

    def _run(self, notifier):
        notifier.shutdown(5000)
        QApplication.processEvents()

    def test_notify_sends_on_a_thread(self, qapp, monkeypatch):
        calls = []
        monkeypatch.setattr(
            rn, "send_to_channel", lambda c, m, s, timeout=10: calls.append((c, m)) or rn.SendResult(c, True)
        )
        notifier = self._notifier(qapp)
        assert notifier.notify(rn.EVENT_FINISHED, "Clip", "youtube.com", "clip.mp4") is True
        self._run(notifier)
        assert [c for c, _m in calls] == ["discord"]
        assert "clip.mp4" in calls[0][1].body

    def test_events_can_be_switched_off(self, qapp):
        notifier = self._notifier(qapp, remote_notify_finished=False)
        assert notifier.notify(rn.EVENT_FINISHED, "Clip") is False
        notifier = self._notifier(qapp, remote_notify_failed=False)
        assert notifier.notify(rn.EVENT_FAILED, "Clip") is False

    def test_no_channel_no_send(self, qapp):
        assert self._notifier(qapp, remote_notify_channels=[]).notify(rn.EVENT_FINISHED, "x") is False

    def test_never_raises(self, qapp):
        def bad():
            raise RuntimeError("config broke")

        notifier = rn.RemoteNotifier(bad, MemorySecretStore())
        assert notifier.notify(rn.EVENT_FAILED, "x") is False

    def test_send_test_reports_back(self, qapp, monkeypatch):
        monkeypatch.setattr(rn, "send_to_channel", lambda c, m, s, timeout=10: rn.SendResult(c, False, rn.ERR_TIMEOUT))
        notifier = self._notifier(qapp)
        got = []
        notifier.test_finished.connect(lambda *a: got.append(a))
        notifier.send_test("slack", _settings())
        self._run(notifier)
        assert got == [("slack", False, rn.ERR_TIMEOUT)]


class TestQueueIntegration:
    def _queue(self, notifier):
        from src.backend.queue_manager import QueueManager

        return QueueManager(remote_notifier=notifier)

    def _task(self):
        from src.models.download_task import DownloadTask

        return DownloadTask(
            url="https://www.youtube.com/watch?v=abc", output_directory="x", quality="Best Quality", title="Clip"
        )

    def test_finished_and_failed_reach_the_notifier(self, qapp):
        notifier = MagicMock()
        queue = self._queue(notifier)
        task = self._task()
        queue._notify_remote("finished", task, "clip.mp4")
        queue._notify_remote("failed", task, "Video unavailable")
        assert notifier.notify.call_args_list[0].args == ("finished", "Clip", "youtube.com", "clip.mp4")
        assert notifier.notify.call_args_list[1].args == ("failed", "Clip", "youtube.com", "Video unavailable")

    def test_a_broken_notifier_never_reaches_the_queue(self, qapp):
        notifier = MagicMock()
        notifier.notify.side_effect = RuntimeError("boom")
        self._queue(notifier)._notify_remote("finished", self._task(), "x")

    def test_no_notifier_is_fine(self, qapp):
        self._queue(None)._notify_remote("finished", self._task(), "x")
