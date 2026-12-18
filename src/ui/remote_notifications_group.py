"""
"Remote notifications" group of the Settings tab.

One row per channel (Discord, Slack, Telegram, email, webhook) with an on
switch, its fields and a "Send test" button, and one checkbox per event.

The non-secret values go to the config (``config_values()``). The secrets
(webhook URLs, bot token, SMTP password) go to the secret store
(``save_secrets()``) and never to the config file. Secret fields show dots.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..backend.remote_notifier import (
    CHANNEL_DISCORD,
    CHANNEL_EMAIL,
    CHANNEL_SLACK,
    CHANNEL_TELEGRAM,
    CHANNEL_WEBHOOK,
    CHANNELS,
    SECRET_DISCORD_URL,
    SECRET_SLACK_URL,
    SECRET_SMTP_PASSWORD,
    SECRET_TELEGRAM_TOKEN,
    SECRET_WEBHOOK_URL,
    RemoteNotifier,
    RemoteSettings,
)
from ..backend.secret_store import SecretStore, get_secret_store
from ..models.app_config import AppConfig
from ..utils.translations import tr

_CHANNEL_NAME_KEYS = {
    CHANNEL_DISCORD: "rnotify_channel_discord",
    CHANNEL_SLACK: "rnotify_channel_slack",
    CHANNEL_TELEGRAM: "rnotify_channel_telegram",
    CHANNEL_EMAIL: "rnotify_channel_email",
    CHANNEL_WEBHOOK: "rnotify_channel_webhook",
}


def _ltr(edit: QWidget) -> QWidget:
    """Addresses, hosts and tokens are left to right, also in a Hebrew window."""
    edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    return edit


def _secret_edit() -> QLineEdit:
    edit = QLineEdit()
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    edit.setClearButtonEnabled(True)
    edit.setPlaceholderText("https://hooks.example.net/...")
    return _ltr(edit)  # type: ignore[return-value]


class RemoteNotificationsGroup(QGroupBox):
    """Settings group for the remote notifications."""

    def __init__(
        self,
        notifier: RemoteNotifier | None = None,
        store: SecretStore | None = None,
        parent=None,
    ):
        super().__init__(tr("settings_remote_notifications"), parent)
        self._notifier = notifier
        self._store = store or get_secret_store()
        self._checks: dict[str, QCheckBox] = {}
        self._test_buttons: dict[str, QPushButton] = {}
        self._build()
        if notifier is not None:
            notifier.test_finished.connect(self._on_test_finished)

    # ------------------------------------------------------------ build

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 12)
        layout.setSpacing(8)

        intro = QLabel(tr("rnotify_intro"))
        intro.setWordWrap(True)
        intro.setProperty("labelStyle", "secondary")
        layout.addWidget(intro)

        self.finished_checkbox = QCheckBox(tr("rnotify_event_finished"))
        self.failed_checkbox = QCheckBox(tr("rnotify_event_failed"))
        layout.addWidget(self.finished_checkbox)
        layout.addWidget(self.failed_checkbox)

        # Discord
        self.discord_url = _secret_edit()
        self._add_channel(layout, CHANNEL_DISCORD, [(tr("rnotify_label_webhook_url"), self.discord_url)])

        # Slack
        self.slack_url = _secret_edit()
        self._add_channel(layout, CHANNEL_SLACK, [(tr("rnotify_label_webhook_url"), self.slack_url)])

        # Telegram
        self.telegram_token = _secret_edit()
        self.telegram_token.setPlaceholderText("123456:abc")  # i18n-ok: example value or protocol name
        self.telegram_chat_id = _ltr(QLineEdit())
        self.telegram_chat_id.setPlaceholderText("12345")
        self._add_channel(
            layout,
            CHANNEL_TELEGRAM,
            [
                (tr("rnotify_label_bot_token"), self.telegram_token),
                (tr("rnotify_label_chat_id"), self.telegram_chat_id),
            ],
        )

        # Email
        self.smtp_host = _ltr(QLineEdit())
        self.smtp_host.setPlaceholderText("smtp.example.net")  # i18n-ok: example value or protocol name
        self.smtp_port = _ltr(QSpinBox())
        self.smtp_port.setRange(1, 65535)
        self.smtp_port.setValue(587)
        self.smtp_security = QComboBox()
        self.smtp_security.addItem("STARTTLS", "starttls")  # i18n-ok: example value or protocol name
        self.smtp_security.addItem("SSL", "ssl")  # i18n-ok: example value or protocol name
        self.smtp_user = _ltr(QLineEdit())
        self.smtp_password = _secret_edit()
        self.smtp_password.setPlaceholderText("")
        self.smtp_from = _ltr(QLineEdit())
        self.smtp_from.setPlaceholderText("me@example.net")  # i18n-ok: example value or protocol name
        self.smtp_to = _ltr(QLineEdit())
        self.smtp_to.setPlaceholderText("me@example.net")  # i18n-ok: example value or protocol name
        self._add_channel(
            layout,
            CHANNEL_EMAIL,
            [
                (tr("rnotify_label_smtp_host"), self.smtp_host),
                (tr("rnotify_label_port"), self.smtp_port),
                (tr("rnotify_label_security"), self.smtp_security),
                (tr("rnotify_label_user"), self.smtp_user),
                (tr("rnotify_label_smtp_pass"), self.smtp_password),
                (tr("rnotify_label_from"), self.smtp_from),
                (tr("rnotify_label_to"), self.smtp_to),
            ],
        )

        # Generic webhook
        self.webhook_url = _secret_edit()
        self.webhook_format = QComboBox()
        self.webhook_format.addItem("JSON", "json")
        self.webhook_format.addItem(tr("rnotify_format_text"), "text")
        self._add_channel(
            layout,
            CHANNEL_WEBHOOK,
            [(tr("rnotify_label_webhook_url"), self.webhook_url), (tr("rnotify_label_format"), self.webhook_format)],
        )

        self.secret_note = QLabel(tr("rnotify_memory_note"))
        self.secret_note.setWordWrap(True)
        self.secret_note.setProperty("labelStyle", "secondary")
        layout.addWidget(self.secret_note)

        self.test_status = QLabel("")
        self.test_status.setWordWrap(True)
        self.test_status.setAccessibleName(tr("rnotify_test_status_name"))
        layout.addWidget(self.test_status)

    def _add_channel(self, layout: QVBoxLayout, channel: str, rows: list[tuple[str, QWidget]]) -> None:
        box = QWidget()
        box.setObjectName("formRow")
        outer = QVBoxLayout(box)
        outer.setContentsMargins(0, 4, 0, 0)
        outer.setSpacing(4)

        head = QHBoxLayout()
        check = QCheckBox(tr(_CHANNEL_NAME_KEYS[channel]))
        button = QPushButton(tr("rnotify_button_test"))
        button.setEnabled(self._notifier is not None)
        button.clicked.connect(lambda _checked=False, c=channel: self._send_test(c))
        head.addWidget(check)
        head.addStretch()
        head.addWidget(button)
        outer.addLayout(head)

        form = QFormLayout()
        form.setContentsMargins(24, 0, 0, 0)
        for label, field_widget in rows:
            form.addRow(label, field_widget)
        outer.addLayout(form)
        layout.addWidget(box)

        self._checks[channel] = check
        self._test_buttons[channel] = button

    # ------------------------------------------------------------ data

    def load(self, config: AppConfig) -> None:
        """Show the saved settings. Secrets come from the secret store."""
        for channel, check in self._checks.items():
            check.setChecked(channel in (config.remote_notify_channels or []))
        self.finished_checkbox.setChecked(config.remote_notify_finished)
        self.failed_checkbox.setChecked(config.remote_notify_failed)
        self.telegram_chat_id.setText(config.telegram_chat_id)
        self.smtp_host.setText(config.smtp_host)
        try:
            self.smtp_port.setValue(int(config.smtp_port))
        except (TypeError, ValueError):
            self.smtp_port.setValue(587)
        self.smtp_security.setCurrentIndex(max(self.smtp_security.findData(config.smtp_security), 0))
        self.smtp_user.setText(config.smtp_user)
        self.smtp_from.setText(config.smtp_from)
        self.smtp_to.setText(config.smtp_to)
        self.webhook_format.setCurrentIndex(max(self.webhook_format.findData(config.webhook_format), 0))
        self.discord_url.setText(self._store.get(SECRET_DISCORD_URL))
        self.slack_url.setText(self._store.get(SECRET_SLACK_URL))
        self.telegram_token.setText(self._store.get(SECRET_TELEGRAM_TOKEN))
        self.smtp_password.setText(self._store.get(SECRET_SMTP_PASSWORD))
        self.webhook_url.setText(self._store.get(SECRET_WEBHOOK_URL))
        self.secret_note.setVisible(not self._store.persistent)

    def config_values(self) -> dict:
        """The non-secret settings, as AppConfig fields."""
        return {
            "remote_notify_channels": [c for c in CHANNELS if self._checks[c].isChecked()],
            "remote_notify_finished": self.finished_checkbox.isChecked(),
            "remote_notify_failed": self.failed_checkbox.isChecked(),
            "telegram_chat_id": self.telegram_chat_id.text().strip(),
            "smtp_host": self.smtp_host.text().strip(),
            "smtp_port": self.smtp_port.value(),
            "smtp_security": self.smtp_security.currentData() or "starttls",
            "smtp_user": self.smtp_user.text().strip(),
            "smtp_from": self.smtp_from.text().strip(),
            "smtp_to": self.smtp_to.text().strip(),
            "webhook_format": self.webhook_format.currentData() or "json",
        }

    def secret_values(self) -> dict[str, str]:
        """The secrets as typed (store key to value)."""
        return {
            SECRET_DISCORD_URL: self.discord_url.text().strip(),
            SECRET_SLACK_URL: self.slack_url.text().strip(),
            SECRET_TELEGRAM_TOKEN: self.telegram_token.text().strip(),
            SECRET_SMTP_PASSWORD: self.smtp_password.text(),
            SECRET_WEBHOOK_URL: self.webhook_url.text().strip(),
        }

    def save_secrets(self) -> bool:
        """Write the secrets to the secret store. Return False if one could not be saved."""
        ok = True
        for key, value in self.secret_values().items():
            if not self._store.set(key, value):
                ok = False
        return ok

    def clear_secrets(self) -> None:
        """Remove all secrets from the store (Reset to defaults)."""
        for key in self.secret_values():
            self._store.delete(key)

    def current_settings(self) -> RemoteSettings:
        """The values on screen, saved or not (used by "Send test")."""
        values = self.config_values()
        return RemoteSettings(
            channels=list(values["remote_notify_channels"]),
            on_finished=values["remote_notify_finished"],
            on_failed=values["remote_notify_failed"],
            telegram_chat_id=values["telegram_chat_id"],
            smtp_host=values["smtp_host"],
            smtp_port=values["smtp_port"],
            smtp_security=values["smtp_security"],
            smtp_user=values["smtp_user"],
            smtp_from=values["smtp_from"],
            smtp_to=values["smtp_to"],
            webhook_format=values["webhook_format"],
            secrets=self.secret_values(),
        )

    # ------------------------------------------------------------ test

    def _send_test(self, channel: str) -> None:
        if self._notifier is None:
            return
        self._test_buttons[channel].setEnabled(False)
        self.test_status.setText(tr("rnotify_test_sending"))
        self._notifier.send_test(channel, self.current_settings())

    def _on_test_finished(self, channel: str, ok: bool, error: str) -> None:
        button = self._test_buttons.get(channel)
        if button is not None:
            button.setEnabled(True)
        if ok:
            self.test_status.setText(tr("rnotify_test_ok"))
        else:
            reason = tr(f"rnotify_err_{error}") if error else tr("rnotify_err_internal")
            self.test_status.setText(tr("rnotify_test_failed", reason=reason))
