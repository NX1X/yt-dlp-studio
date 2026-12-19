"""Tests for the Remote notifications group in Settings."""

import secrets
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from src.backend import remote_notifier as rn
from src.backend.config_manager import ConfigManager
from src.backend.secret_store import MemorySecretStore, set_secret_store
from src.ui.remote_notifications_group import RemoteNotificationsGroup
from src.ui.settings_tab import SettingsTab


@pytest.fixture
def store():
    memory = MemorySecretStore()
    set_secret_store(memory)
    yield memory
    set_secret_store(None)


def test_group_round_trip_keeps_secrets_out_of_the_config(qtbot, store, tmp_path):
    manager = ConfigManager(tmp_path / "config.json")
    notifier = MagicMock()
    group = RemoteNotificationsGroup(notifier, store)
    qtbot.addWidget(group)
    group.load(manager.get_config())
    group._checks["discord"].setChecked(True)
    group.discord_url.setText("https://hooks.example.net/SECRETPART123")
    group.telegram_token.setText("123456:ABCdefGHIjklMNOpqr_example")
    group.telegram_chat_id.setText("12345")
    fake_smtp_pass = secrets.token_hex(8)
    group.smtp_password.setText(fake_smtp_pass)
    group.failed_checkbox.setChecked(False)

    assert manager.update_config(**group.config_values())
    assert group.save_secrets()

    text = (tmp_path / "config.json").read_text(encoding="utf-8")
    assert "SECRETPART123" not in text
    assert "ABCdefGHI" not in text
    assert fake_smtp_pass not in text
    config = manager.get_config()
    assert config.remote_notify_channels == ["discord"]
    assert config.remote_notify_failed is False
    assert store.get(rn.SECRET_DISCORD_URL) == "https://hooks.example.net/SECRETPART123"

    other = RemoteNotificationsGroup(notifier, store)

    qtbot.addWidget(other)
    other.load(config)
    assert other.discord_url.text().endswith("SECRETPART123")
    assert other._checks["discord"].isChecked()
    assert other.telegram_chat_id.text() == "12345"


def test_secret_fields_show_dots(qtbot, store):
    group = RemoteNotificationsGroup(None, store)
    qtbot.addWidget(group)
    for edit in (group.discord_url, group.slack_url, group.telegram_token, group.smtp_password, group.webhook_url):
        assert edit.echoMode().name == "Password"


def test_clear_secrets(qtbot, store):
    group = RemoteNotificationsGroup(None, store)
    qtbot.addWidget(group)
    store.set(rn.SECRET_WEBHOOK_URL, "https://ntfy.example.net/t")
    group.clear_secrets()
    assert store.get(rn.SECRET_WEBHOOK_URL) == ""


def test_test_button_uses_the_values_on_screen(qtbot, store):
    notifier = MagicMock()
    group = RemoteNotificationsGroup(notifier, store)
    qtbot.addWidget(group)
    group.slack_url.setText("https://hooks.example.net/slack-test")
    group._test_buttons["slack"].click()
    channel, settings = notifier.send_test.call_args.args
    assert channel == "slack"
    assert settings.secrets[rn.SECRET_SLACK_URL] == "https://hooks.example.net/slack-test"
    assert not group._test_buttons["slack"].isEnabled()
    group._on_test_finished("slack", True, "")
    assert group._test_buttons["slack"].isEnabled()
    group._on_test_finished("slack", False, rn.ERR_TIMEOUT)
    assert group.test_status.text()


def test_test_buttons_are_off_without_a_notifier(qtbot, store):
    group = RemoteNotificationsGroup(None, store)
    qtbot.addWidget(group)
    assert all(not b.isEnabled() for b in group._test_buttons.values())


def test_address_fields_stay_left_to_right(qtbot, store):
    group = RemoteNotificationsGroup(None, store)
    qtbot.addWidget(group)
    for edit in (group.discord_url, group.smtp_host, group.smtp_from, group.telegram_chat_id):
        assert edit.layoutDirection() == Qt.LayoutDirection.LeftToRight


def test_hebrew_group_builds_in_rtl(qtbot, store):
    from src.utils.translations import get_translation_manager

    manager = get_translation_manager()
    old = manager.get_language()
    manager.set_language("he")
    QApplication.instance().setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    try:
        group = RemoteNotificationsGroup(MagicMock(), store)
        qtbot.addWidget(group)
        assert group.title() == "התראות מרוחקות"
        assert group._test_buttons["discord"].text() == "שלח בדיקה"
        assert group.layoutDirection() == Qt.LayoutDirection.RightToLeft
        group._on_test_finished("discord", False, rn.ERR_TLS)
        assert "בדיקת האישור" in group.test_status.text()
    finally:
        QApplication.instance().setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        manager.set_language(old)


def test_settings_tab_saves_non_secrets_only(qtbot, store, tmp_path):
    manager = ConfigManager(tmp_path / "config.json")
    manager.get_config().output_directory = str(tmp_path)
    tab = SettingsTab(manager, remote_notifier=MagicMock())
    qtbot.addWidget(tab)
    tab.output_input.setText(str(tmp_path))
    tab.remote_group._checks["webhook"].setChecked(True)
    tab.remote_group.webhook_url.setText("https://ntfy.example.net/SECRETTOPIC")
    tab._save_settings()
    assert "SECRETTOPIC" not in (tmp_path / "config.json").read_text(encoding="utf-8")
    assert manager.get_config().remote_notify_channels == ["webhook"]
    assert store.get(rn.SECRET_WEBHOOK_URL).endswith("SECRETTOPIC")
