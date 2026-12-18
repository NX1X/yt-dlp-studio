"""
Tests for the main window: the silent update check at start-up and the tabs.

The update thread and the update dialog are replaced with mocks, so no test
uses the network or opens a real dialog.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest

import src.backend.history_manager as hm_module
import src.ui.main_window as mw_module
import src.ui.update_dialog as ud_module
from src.backend.config_manager import ConfigManager
from src.backend.update_checker import UpdateCheckResult
from src.utils.translations import get_translation_manager


@pytest.fixture(autouse=True)
def force_english_ui():
    tm = get_translation_manager()
    tm.set_language("en")
    yield
    tm.set_language("en")


@pytest.fixture
def config_manager(tmp_path):
    out_dir = tmp_path / "downloads"
    out_dir.mkdir()
    manager = ConfigManager(config_path=tmp_path / "config.json")
    manager.load_config()
    manager.update_config(output_directory=str(out_dir), check_updates_on_startup=False)
    return manager


@pytest.fixture
def update_thread(monkeypatch):
    """Replace the background update thread; ``created`` lists the threads made."""
    created = []

    def factory(parent=None):
        thread = MagicMock(name="UpdateCheckThread")
        created.append(thread)
        return thread

    monkeypatch.setattr(ud_module, "UpdateCheckThread", factory)
    return created


@pytest.fixture
def update_dialog(monkeypatch):
    dialog_class = MagicMock(name="UpdateDialog")
    monkeypatch.setattr(ud_module, "UpdateDialog", dialog_class)
    return dialog_class


@pytest.fixture
def make_window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(mw_module, "APP_DATA_DIR", tmp_path)
    monkeypatch.setattr(hm_module, "APP_DATA_DIR", tmp_path)
    windows = []

    def _make(config_manager):
        window = mw_module.MainWindow(config_manager)
        qtbot.addWidget(window)
        windows.append(window)
        return window

    yield _make
    for window in windows:
        window.notification_manager.hide_tray_icon()


def _hours_ago(hours):
    return (datetime.now(UTC) - timedelta(hours=hours)).isoformat()


class TestStartupUpdateCheck:
    def test_off_by_default_starts_no_thread(self, make_window, config_manager, update_thread):
        make_window(config_manager)
        assert update_thread == []

    def test_on_starts_one_background_check(self, make_window, config_manager, update_thread):
        config_manager.update_config(check_updates_on_startup=True, last_update_check="")
        window = make_window(config_manager)
        assert len(update_thread) == 1
        update_thread[0].start.assert_called_once_with()
        # The result is handled by the window.
        update_thread[0].check_complete.connect.assert_called_once_with(window._on_startup_update_check)

    def test_checked_within_a_day_is_skipped(self, make_window, config_manager, update_thread):
        config_manager.update_config(check_updates_on_startup=True, last_update_check=_hours_ago(2))
        make_window(config_manager)
        assert update_thread == []

    def test_checked_more_than_a_day_ago_runs_again(self, make_window, config_manager, update_thread):
        config_manager.update_config(check_updates_on_startup=True, last_update_check=_hours_ago(25))
        make_window(config_manager)
        assert len(update_thread) == 1

    def test_broken_timestamp_runs_the_check(self, make_window, config_manager, update_thread):
        config_manager.update_config(check_updates_on_startup=True, last_update_check="not a date")
        make_window(config_manager)
        assert len(update_thread) == 1


class TestStartupUpdateResult:
    @pytest.fixture
    def window(self, make_window, config_manager):
        return make_window(config_manager)

    def test_failed_check_is_silent_and_not_recorded(self, window, config_manager, update_dialog):
        window._on_startup_update_check(UpdateCheckResult(error="network"))
        update_dialog.assert_not_called()
        assert config_manager.get_config().last_update_check == ""

    def test_no_update_records_the_check_time(self, window, config_manager, update_dialog):
        window._on_startup_update_check(UpdateCheckResult(update_available=False))
        update_dialog.assert_not_called()
        stamp = config_manager.get_config().last_update_check
        assert abs((datetime.now(UTC) - datetime.fromisoformat(stamp)).total_seconds()) < 60

    def test_new_release_opens_the_update_dialog(self, window, config_manager, update_dialog):
        release = {"version": "9.9.9", "url": "https://other.example/release"}
        window._on_startup_update_check(UpdateCheckResult(update_available=True, release_info=release))
        update_dialog.assert_called_once_with(release, window, config_manager)
        update_dialog.return_value.exec.assert_called_once_with()
        assert config_manager.get_config().last_update_check

    def test_skipped_version_does_not_ask_again(self, window, config_manager, update_dialog):
        config_manager.update_config(skipped_update_version="9.9.9")
        release = {"version": "9.9.9"}
        window._on_startup_update_check(UpdateCheckResult(update_available=True, release_info=release))
        update_dialog.assert_not_called()
        # The check still counts as done, so it is not repeated at once.
        assert config_manager.get_config().last_update_check

    def test_a_newer_version_than_the_skipped_one_asks(self, window, config_manager, update_dialog):
        config_manager.update_config(skipped_update_version="9.9.8")
        release = {"version": "9.9.9"}
        window._on_startup_update_check(UpdateCheckResult(update_available=True, release_info=release))
        update_dialog.assert_called_once()

    def test_update_flag_without_release_info_shows_nothing(self, window, update_dialog):
        window._on_startup_update_check(UpdateCheckResult(update_available=True, release_info=None))
        update_dialog.assert_not_called()


class TestQtTranslator:
    @pytest.fixture
    def app(self, monkeypatch):
        fake_app = MagicMock(name="QApplication.instance()")
        qapp = MagicMock(name="QApplication")
        qapp.instance.return_value = fake_app
        monkeypatch.setattr(mw_module, "QApplication", qapp)
        return fake_app

    def test_english_installs_no_qt_translator(self, make_window, config_manager, app):
        window = make_window(config_manager)
        window._install_qt_translator("en")
        app.installTranslator.assert_not_called()
        assert getattr(window, "_qt_translator", None) is None

    def test_a_language_without_a_file_keeps_qt_english(self, make_window, config_manager, app, monkeypatch):
        window = make_window(config_manager)
        monkeypatch.setattr(mw_module, "QTranslator", lambda parent=None: MagicMock(load=MagicMock(return_value=False)))
        window._install_qt_translator("xx")
        app.installTranslator.assert_not_called()

    def test_a_found_file_is_installed_and_replaced_on_the_next_change(
        self, make_window, config_manager, app, monkeypatch
    ):
        window = make_window(config_manager)
        made = []

        def factory(parent=None):
            translator = MagicMock(load=MagicMock(return_value=True))
            made.append(translator)
            return translator

        monkeypatch.setattr(mw_module, "QTranslator", factory)
        window._install_qt_translator("he")
        app.installTranslator.assert_called_once_with(made[0])
        window._install_qt_translator("en")
        app.removeTranslator.assert_called_once_with(made[0])
        assert window._qt_translator is None
