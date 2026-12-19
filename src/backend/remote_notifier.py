"""
Remote notifications: send a short message to Discord, Slack, Telegram,
email (the user's own SMTP account) or a generic webhook when a download
finishes or fails.

No server of ours is involved: the message goes straight from the app to the
service. Only the standard library is used for the network.

Rules kept here:

* Web addresses must be https. A redirect is never followed.
* SMTP checks the server certificate (``ssl.create_default_context``).
* Every send has a timeout (``SEND_TIMEOUT_S``) and runs in a ``QThread``.
* A failure writes one short warning (channel and a short reason code, never
  the address, the token or the server text) and never reaches a download.
* Secrets come from the secret store, never from the config file.
"""

from __future__ import annotations

import contextlib
import json
import re
import smtplib
import socket
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from email.message import EmailMessage
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QThread, Signal

from ..models.app_config import AppConfig
from ..utils.constants import APP_NAME
from ..utils.logger import get_logger
from ..utils.translations import tr
from .secret_store import SecretStore, get_secret_store

logger = get_logger()

SEND_TIMEOUT_S = 10
MAX_URL_LENGTH = 2000

CHANNEL_DISCORD = "discord"
CHANNEL_SLACK = "slack"
CHANNEL_TELEGRAM = "telegram"
CHANNEL_EMAIL = "email"
CHANNEL_WEBHOOK = "webhook"
CHANNELS = (CHANNEL_DISCORD, CHANNEL_SLACK, CHANNEL_TELEGRAM, CHANNEL_EMAIL, CHANNEL_WEBHOOK)

EVENT_FINISHED = "finished"
EVENT_FAILED = "failed"

# Secret store keys
SECRET_DISCORD_URL = "discord_webhook_url"  # noqa: S105  # a key name, not a secret
SECRET_SLACK_URL = "slack_webhook_url"  # noqa: S105
SECRET_TELEGRAM_TOKEN = "telegram_bot_token"  # noqa: S105
SECRET_SMTP_PASSWORD = "smtp_password"  # noqa: S105
SECRET_WEBHOOK_URL = "webhook_url"  # noqa: S105
ALL_SECRET_KEYS = (
    SECRET_DISCORD_URL,
    SECRET_SLACK_URL,
    SECRET_TELEGRAM_TOKEN,
    SECRET_SMTP_PASSWORD,
    SECRET_WEBHOOK_URL,
)

# Short error codes (the UI shows them as text, the log shows them as is)
ERR_NOT_CONFIGURED = "not_configured"
ERR_HTTPS_ONLY = "https_only"
ERR_BAD_ADDRESS = "bad_address"
ERR_TIMEOUT = "timeout"
ERR_NETWORK = "network"
ERR_TLS = "tls"
ERR_AUTH = "auth"
ERR_REJECTED = "rejected"
ERR_INTERNAL = "internal"

_DISCORD_LIMIT = 2000
_SLACK_LIMIT = 3000
_TELEGRAM_LIMIT = 4096
_JSON = "application/json"
_TOKEN_RE = re.compile(r"^\d{3,}:[A-Za-z0-9_-]{10,}$")
_CHAT_ID_RE = re.compile(r"^(-?\d{1,20}|@\w{3,64})$", re.ASCII)
_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+$")
_HOST_RE = re.compile(r"^[A-Za-z0-9.-]+$|^\[[0-9A-Fa-f:.]+\]$")


@dataclass
class NotifyMessage:
    """What is sent: a short title and the body lines, already in the app language."""

    title: str
    body: str
    # Fields for the generic JSON webhook
    event: str = ""
    site: str = ""
    status: str = ""
    name: str = ""

    @property
    def text(self) -> str:
        return f"{self.title}\n{self.body}"


@dataclass
class SendResult:
    """Result of one send. ``error`` is a short code from the ERR_* list."""

    channel: str
    ok: bool
    error: str = ""


@dataclass
class RemoteSettings:
    """Non-secret settings plus the secrets, read for one send."""

    channels: list[str] = field(default_factory=list)
    on_finished: bool = True
    on_failed: bool = True
    telegram_chat_id: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: str = "starttls"
    smtp_user: str = ""
    smtp_from: str = ""
    smtp_to: str = ""
    webhook_format: str = "json"
    secrets: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_config(cls, config: AppConfig, store: SecretStore | None = None) -> RemoteSettings:
        """Read the non-secret part from the config and the secrets from the store."""
        store = store or get_secret_store()
        channels = [c for c in (config.remote_notify_channels or []) if c in CHANNELS]
        try:
            port = int(config.smtp_port)
        except (TypeError, ValueError):
            port = 587
        return cls(
            channels=channels,
            on_finished=bool(config.remote_notify_finished),
            on_failed=bool(config.remote_notify_failed),
            telegram_chat_id=str(config.telegram_chat_id or "").strip(),
            smtp_host=str(config.smtp_host or "").strip(),
            smtp_port=port,
            smtp_security="ssl" if config.smtp_security == "ssl" else "starttls",
            smtp_user=str(config.smtp_user or ""),
            smtp_from=str(config.smtp_from or "").strip(),
            smtp_to=str(config.smtp_to or "").strip(),
            webhook_format="text" if config.webhook_format == "text" else "json",
            secrets={key: store.get(key) for key in ALL_SECRET_KEYS},
        )


# ------------------------------------------------------------ validation


def validate_https_url(url: str) -> str:
    """Return ``ERR_*`` for a bad address, or "" when it is acceptable.

    Loose on purpose: https only, a plausible host, no user name or password
    in the address, no spaces, a sane length.
    """
    url = (url or "").strip()
    if not url:
        return ERR_NOT_CONFIGURED
    if len(url) > MAX_URL_LENGTH or any(ch.isspace() or ord(ch) < 32 for ch in url):
        return ERR_BAD_ADDRESS
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        _ = parts.port  # raises ValueError for a bad port
    except ValueError:
        return ERR_BAD_ADDRESS
    if parts.scheme.lower() != "https":
        return ERR_HTTPS_ONLY
    if not host or not _HOST_RE.match(host) or parts.username or parts.password:
        return ERR_BAD_ADDRESS
    return ""


def redact(text: str, secrets) -> str:
    """Replace every known secret value in ``text``. For log lines."""
    for value in secrets:
        if value and len(value) >= 4:
            text = text.replace(value, "[REDACTED]")
    return text


# ------------------------------------------------------------ HTTP


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: a webhook that redirects is refused."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def _tls_context() -> ssl.SSLContext:
    """TLS 1.2 or newer, with the certificate and the host name checked."""
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _opener() -> urllib.request.OpenerDirector:
    """An opener with https only, certificate checks and no redirects."""
    return urllib.request.build_opener(
        _NoRedirect(),
        urllib.request.HTTPSHandler(context=_tls_context()),
    )


def _post(url: str, body: bytes, content_type: str, timeout: float = SEND_TIMEOUT_S) -> str:
    """POST ``body`` to an https address. Return "" on success or an ERR_* code."""
    error = validate_https_url(url)
    if error:
        return error
    request = urllib.request.Request(  # noqa: S310  # https is checked above
        url,
        data=body,
        method="POST",
        headers={"Content-Type": content_type, "User-Agent": f"{APP_NAME}"},
    )
    try:
        with _opener().open(request, timeout=timeout) as response:  # noqa: S310
            response.read(2048)
            status = getattr(response, "status", 200)
    except urllib.error.HTTPError as http_error:
        return ERR_AUTH if http_error.code in (401, 403) else ERR_REJECTED
    except TimeoutError:
        return ERR_TIMEOUT
    except urllib.error.URLError as url_error:
        reason = url_error.reason
        if isinstance(reason, ssl.SSLError):
            return ERR_TLS
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return ERR_TIMEOUT
        return ERR_NETWORK
    except ssl.SSLError:
        return ERR_TLS
    except (OSError, ValueError):
        return ERR_NETWORK
    return "" if 200 <= int(status) < 300 else ERR_REJECTED


def _json_body(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ------------------------------------------------------------ channels


def send_discord(message: NotifyMessage, settings: RemoteSettings, timeout: float = SEND_TIMEOUT_S) -> str:
    """Discord webhook: JSON ``{"content": text}``."""
    url = settings.secrets.get(SECRET_DISCORD_URL, "")
    payload = {"content": _cut(message.text, _DISCORD_LIMIT)}
    return _post(url, _json_body(payload), _JSON, timeout)


def send_slack(message: NotifyMessage, settings: RemoteSettings, timeout: float = SEND_TIMEOUT_S) -> str:
    """Slack incoming webhook: JSON ``{"text": text}``."""
    url = settings.secrets.get(SECRET_SLACK_URL, "")
    payload = {"text": _cut(message.text, _SLACK_LIMIT)}
    return _post(url, _json_body(payload), _JSON, timeout)


def telegram_url(token: str) -> str:
    """The Bot API address for sendMessage."""
    return f"https://api.telegram.org/bot{token}/sendMessage"


def send_telegram(message: NotifyMessage, settings: RemoteSettings, timeout: float = SEND_TIMEOUT_S) -> str:
    """Telegram Bot API sendMessage: JSON ``{"chat_id": ..., "text": ...}``."""
    token = settings.secrets.get(SECRET_TELEGRAM_TOKEN, "").strip()
    chat_id = settings.telegram_chat_id
    if not token or not chat_id:
        return ERR_NOT_CONFIGURED
    if not _TOKEN_RE.match(token) or not _CHAT_ID_RE.match(chat_id):
        return ERR_BAD_ADDRESS
    payload = {"chat_id": chat_id, "text": _cut(message.text, _TELEGRAM_LIMIT)}
    return _post(telegram_url(token), _json_body(payload), _JSON, timeout)


def send_webhook(message: NotifyMessage, settings: RemoteSettings, timeout: float = SEND_TIMEOUT_S) -> str:
    """Generic webhook (ntfy and others): JSON or plain text."""
    url = settings.secrets.get(SECRET_WEBHOOK_URL, "")
    if settings.webhook_format == "text":
        return _post(url, message.text.encode("utf-8"), "text/plain; charset=utf-8", timeout)
    payload = {
        "app": APP_NAME,
        "event": message.event,
        "title": message.title,
        "site": message.site,
        "status": message.status,
        "name": message.name,
        "message": message.body,
    }
    return _post(url, _json_body(payload), _JSON, timeout)


def _split_addresses(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,;]", value) if part.strip()]


def _email_settings_error(settings: RemoteSettings, sender: str, recipients: list[str]) -> str:
    """ "" if the SMTP settings can be used, else an ERR_* code."""
    if not settings.smtp_host or not sender or not recipients:
        return ERR_NOT_CONFIGURED
    if not _HOST_RE.match(settings.smtp_host) or not (1 <= settings.smtp_port <= 65535):
        return ERR_BAD_ADDRESS
    if not _EMAIL_RE.match(sender) or not all(_EMAIL_RE.match(r) for r in recipients):
        return ERR_BAD_ADDRESS
    if any(ch in settings.smtp_user for ch in "\r\n"):
        return ERR_BAD_ADDRESS
    return ""


def _smtp_connect(settings: RemoteSettings, context: ssl.SSLContext, timeout: float) -> smtplib.SMTP:
    """An SMTP connection that is already encrypted (SSL, or STARTTLS at once)."""
    if settings.smtp_security == "ssl":
        return smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=timeout, context=context)
    server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=timeout)
    with contextlib.ExitStack() as close_on_error:
        close_on_error.callback(server.close)
        server.starttls(context=context)
        close_on_error.pop_all()
    return server


def send_email(message: NotifyMessage, settings: RemoteSettings, timeout: float = SEND_TIMEOUT_S) -> str:
    """Email through the user's own SMTP account (STARTTLS or SSL, certificate checked)."""
    recipients = _split_addresses(settings.smtp_to)
    sender = settings.smtp_from
    error = _email_settings_error(settings, sender, recipients)
    if error:
        return error

    email = EmailMessage()
    email["Subject"] = message.title.replace("\r", " ").replace("\n", " ")[:200]
    email["From"] = sender
    email["To"] = ", ".join(recipients)
    email.set_content(message.body)

    password = settings.secrets.get(SECRET_SMTP_PASSWORD, "")
    try:
        with _smtp_connect(settings, _tls_context(), timeout) as server:
            if settings.smtp_user:
                server.login(settings.smtp_user, password)
            server.send_message(email)
    except smtplib.SMTPAuthenticationError:
        return ERR_AUTH
    except ssl.SSLError:
        return ERR_TLS
    except TimeoutError:
        return ERR_TIMEOUT
    except smtplib.SMTPException:
        return ERR_REJECTED
    except (OSError, ValueError):
        return ERR_NETWORK
    return ""


_SENDERS: dict[str, Callable[..., str]] = {
    CHANNEL_DISCORD: send_discord,
    CHANNEL_SLACK: send_slack,
    CHANNEL_TELEGRAM: send_telegram,
    CHANNEL_EMAIL: send_email,
    CHANNEL_WEBHOOK: send_webhook,
}


def send_to_channel(
    channel: str, message: NotifyMessage, settings: RemoteSettings, timeout: float = SEND_TIMEOUT_S
) -> SendResult:
    """Send to one channel. Never raises. A failure logs one short warning."""
    sender = _SENDERS.get(channel)
    if sender is None:
        return SendResult(channel, False, ERR_INTERNAL)
    try:
        error = sender(message, settings, timeout)
    except Exception as unexpected:
        # Only the class name: the text may hold an address or a token.
        logger.warning(f"Remote notification to {channel} failed: {type(unexpected).__name__}")
        return SendResult(channel, False, ERR_INTERNAL)
    if error:
        logger.warning(f"Remote notification to {channel} failed: {error}")
        return SendResult(channel, False, error)
    logger.info(f"Remote notification sent to {channel}")
    return SendResult(channel, True)


# ------------------------------------------------------------ messages


def build_message(event: str, title: str, site: str, detail: str = "") -> NotifyMessage:
    """Build the message in the app language. ``detail`` is the file name or the error reason.

    A file name is only the name, never a full path.
    """
    failed = event == EVENT_FAILED
    heading = tr("notif_download_error") if failed else tr("notif_download_complete")
    status = tr("status_failed") if failed else tr("status_completed")
    detail = (detail or "").replace("\r", " ").strip()
    lines = [f"{tr('rnotify_label_title')}: {title}" if title else ""]
    lines.append(f"{tr('rnotify_label_site')}: {site}" if site else "")
    lines.append(f"{tr('rnotify_label_status')}: {status}")
    if detail:
        label = tr("rnotify_label_reason") if failed else tr("rnotify_label_file")
        lines.append(f"{label}: {detail[:300]}")
    return NotifyMessage(
        title=f"{APP_NAME}: {heading}",
        body="\n".join(line for line in lines if line),
        event=event,
        site=site,
        status=status,
        name=title,
    )


def build_test_message() -> NotifyMessage:
    """The message of the "Send test" button."""
    return NotifyMessage(
        title=f"{APP_NAME}: {tr('rnotify_test_title')}",
        body=tr("rnotify_test_body"),
        event="test",
        status="test",
    )


# ------------------------------------------------------------ threads


class _SendThread(QThread):
    """Sends one message to some channels, off the GUI thread."""

    result = Signal(str, bool, str)  # channel, ok, error code

    def __init__(self, channels: list[str], message: NotifyMessage, settings: RemoteSettings, parent=None):
        super().__init__(parent)
        self._channels = channels
        self._message = message
        self._settings = settings

    def run(self) -> None:  # noqa: D102
        for channel in self._channels:
            try:
                outcome = send_to_channel(channel, self._message, self._settings)
            except Exception:  # pragma: no cover - send_to_channel does not raise
                outcome = SendResult(channel, False, ERR_INTERNAL)
            self.result.emit(outcome.channel, outcome.ok, outcome.error)


class RemoteNotifier(QObject):
    """Sends the finish and fail messages. Create it on the GUI thread."""

    test_finished = Signal(str, bool, str)  # channel, ok, error code

    def __init__(self, config_provider: Callable[[], AppConfig], store: SecretStore | None = None, parent=None):
        super().__init__(parent)
        self._config_provider = config_provider
        self._store = store
        self._threads: set[_SendThread] = set()

    def _settings(self) -> RemoteSettings:
        return RemoteSettings.from_config(self._config_provider(), self._store)

    def notify(self, event: str, title: str, site: str = "", detail: str = "") -> bool:
        """Start a send for a finished or failed download. Never raises.

        Returns True if a send was started.
        """
        try:
            settings = self._settings()
            wanted = settings.on_finished if event == EVENT_FINISHED else settings.on_failed
            if not wanted or not settings.channels:
                return False
            message = build_message(event, title, site, detail)
            self._start(list(settings.channels), message, settings, is_test=False)
            return True
        except Exception as unexpected:
            logger.warning(f"Remote notification not started: {type(unexpected).__name__}")
            return False

    def send_test(self, channel: str, settings: RemoteSettings | None = None) -> bool:
        """Send the test message to one channel. The answer comes as ``test_finished``."""
        try:
            settings = settings or self._settings()
            self._start([channel], build_test_message(), settings, is_test=True)
            return True
        except Exception as unexpected:
            logger.warning(f"Remote test not started: {type(unexpected).__name__}")
            self.test_finished.emit(channel, False, ERR_INTERNAL)
            return False

    def _start(self, channels: list[str], message: NotifyMessage, settings: RemoteSettings, is_test: bool) -> None:
        thread = _SendThread(channels, message, settings, self)
        if is_test:
            thread.result.connect(self.test_finished)
        # A bound method of a QObject is queued to the GUI thread. A lambda
        # would run in the sending thread and free the thread object too early.
        thread.finished.connect(self._reap_threads)
        self._threads.add(thread)
        thread.start()

    def _reap_threads(self) -> None:
        """Drop the threads that have ended (GUI thread)."""
        for thread in [t for t in self._threads if t.isFinished()]:
            self._threads.discard(thread)
            thread.deleteLater()

    def shutdown(self, timeout_ms: int = 3000) -> None:
        """Wait for running sends (each has a timeout). Call before the app quits."""
        for thread in list(self._threads):
            thread.wait(timeout_ms)
        self._reap_threads()
