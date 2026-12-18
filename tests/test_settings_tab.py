"""
Tests for the Settings tab: saving, validation messages, the folder choice,
the language change notice, reset, the manual update check, the theme and
the path helpers.

Message boxes, file dialogs, the browser, the theme manager, the language
file and the update thread are replaced. The config lives in tmp_path.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

import src.ui.settings_tab as st_module
from src.backend.config_manager import ConfigManager
from src.backend.update_checker import UpdateCheckResult
from src.ui.settings_tab import SettingsTab
from src.utils.translations import get_translation_manager, tr


@pytest.fixture(autouse=True)
def english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


@pytest.fixture
def config_manager(tmp_path):
    out_dir = tmp_path / "downloads"
    out_dir.mkdir()
    manager = ConfigManager(config_path=tmp_path / "config.json")
    manager.load_config()
    manager.update_config(output_directory=str(out_dir))
    return manager


@pytest.fixture
def tab(qtbot, config_manager):
    widget = SettingsTab(config_manager)
    qtbot.addWidget(widget)
    return widget


@pytest.fixture
def theme(monkeypatch):
    manager = MagicMock()
    manager.get_current_mode.return_value = None
    monkeypatch.setattr(st_module, "get_theme_manager", lambda: manager)
    return manager


@pytest.fixture(autouse=True)
def no_language_file(monkeypatch):
    saved = []
    monkeypatch.setattr(st_module, "save_language", saved.append)
    return saved


def test_fields_show_the_saved_config(tab, config_manager):
    assert tab.output_input.text() == config_manager.get_config().output_directory
    assert tab.auto_update_checkbox.isChecked() == config_manager.get_config().check_updates_on_startup


def test_old_quality_label_in_the_config_is_still_selected(qtbot, config_manager):
    label = tr("quality_best")
    config_manager.update_config(default_quality=label)
    widget = SettingsTab(config_manager)
    qtbot.addWidget(widget)
    assert widget.quality_combo.currentIndex() >= 0


class TestBrowse:
    def test_chosen_folder_fills_the_field(self, tab, tmp_path):
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(tmp_path)):
            tab._browse_directory()
        assert tab.output_input.text() == str(tmp_path)

    def test_cancel_keeps_the_field(self, tab):
        before = tab.output_input.text()
        with patch.object(QFileDialog, "getExistingDirectory", return_value=""):
            tab._browse_directory()
        assert tab.output_input.text() == before


class TestSave:
    def test_saves_the_checkboxes_and_the_quality(self, tab, config_manager):
        tab.auto_update_checkbox.setChecked(False)
        tab.close_to_tray_checkbox.setChecked(True)
        tab.quality_combo.setCurrentIndex(1)
        quality = tab.quality_combo.currentData()
        tab._save_settings()
        config = config_manager.get_config()
        assert config.check_updates_on_startup is False
        assert config.close_to_tray is True
        assert config.default_quality == quality

    def test_a_new_folder_emits_default_folder_changed(self, qtbot, tab, tmp_path):
        other = tmp_path / "other"
        other.mkdir()
        tab.output_input.setText(str(other))
        with qtbot.waitSignal(tab.default_folder_changed, timeout=1000) as blocker:
            tab._save_settings()
        assert blocker.args == [str(other)]

    def test_the_same_folder_does_not_emit(self, tab):
        received = []
        tab.default_folder_changed.connect(received.append)
        tab._save_settings()
        assert received == []

    def test_close_to_tray_signal_carries_the_checkbox(self, qtbot, tab):
        tab.close_to_tray_checkbox.setChecked(True)
        with qtbot.waitSignal(tab.close_to_tray_changed, timeout=1000) as blocker:
            tab._save_settings()
        assert blocker.args == [True]

    def test_invalid_folder_warns_and_saves_nothing(self, tab, config_manager, tmp_path):
        before = config_manager.get_config().output_directory
        tab.output_input.setText(str(tmp_path / "missing" / "deeper" / "x\0y"))
        with patch.object(QMessageBox, "warning") as warning:
            tab._save_settings()
        warning.assert_called_once()
        assert warning.call_args.args[1] == tr("error_invalid_directory")
        assert config_manager.get_config().output_directory == before

    def test_invalid_advanced_options_warn_and_save_nothing(self, tab, config_manager):
        tab.advanced_options.validation_error = lambda: "bad value"
        with patch.object(QMessageBox, "warning") as warning:
            tab._save_settings()
        assert warning.call_args.args[1] == tr("error_invalid_advanced_settings")
        assert warning.call_args.args[2] == "bad value"

    def test_a_failed_write_shows_the_error_box(self, tab, config_manager, monkeypatch):
        monkeypatch.setattr(config_manager, "update_config", lambda **kw: False)
        with patch.object(QMessageBox, "critical") as critical:
            tab._save_settings()
        assert critical.call_args.args[2] == tr("msg_failed_save_settings")

    def test_the_status_bar_confirms_a_plain_save(self, tab, monkeypatch):
        shown = []
        monkeypatch.setattr(st_module, "show_status", lambda widget, text: shown.append(text))
        tab._save_settings()
        assert shown == [tr("status_settings_saved")]

    def test_a_language_change_is_saved_and_asks_for_a_restart(self, tab, no_language_file):
        index = tab.language_combo.findData("he")
        assert index >= 0
        tab.language_combo.setCurrentIndex(index)
        with patch.object(QMessageBox, "information") as information:
            tab._save_settings()
        assert no_language_file == ["he"]
        assert information.call_args.args[1] == tr("dialog_settings_saved_restart_required")

    def test_the_same_language_is_not_saved_again(self, tab, no_language_file):
        tab._save_settings()
        assert no_language_file == []


class TestReset:
    def test_no_answer_changes_nothing(self, tab, config_manager):
        config_manager.update_config(close_to_tray=True)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            tab._reset_defaults()
        assert config_manager.get_config().close_to_tray is True

    def test_yes_resets_the_config_and_the_fields(self, tab, config_manager, theme):
        config_manager.update_config(close_to_tray=True)
        tab._load_settings()
        assert tab.close_to_tray_checkbox.isChecked()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            tab._reset_defaults()
        assert config_manager.get_config().close_to_tray is False
        assert not tab.close_to_tray_checkbox.isChecked()


class TestUpdateCheck:
    def test_the_button_waits_while_the_thread_runs(self, tab, monkeypatch):
        import src.ui.update_dialog as ud

        monkeypatch.setattr(ud.UpdateCheckThread, "start", MagicMock())
        tab._check_for_updates()
        assert not tab.check_update_button.isEnabled()
        assert tab.check_update_button.text() == tr("button_checking")

    def test_rate_limit_has_its_own_message(self, tab):
        with patch.object(QMessageBox, "warning") as warning:
            tab._on_update_check_finished(UpdateCheckResult(error="rate_limited"))
        assert warning.call_args.args[2] == tr("msg_update_check_rate_limited")
        assert tab.check_update_button.isEnabled()
        assert tab.check_update_button.text() == tr("button_check_for_updates_now")

    def test_other_errors_show_the_reason(self, tab):
        with patch.object(QMessageBox, "warning") as warning:
            tab._on_update_check_finished(UpdateCheckResult(error="network"))
        assert warning.call_args.args[2] == tr("msg_update_check_failed", error="network")

    def test_no_update_says_so_and_records_the_check(self, tab, config_manager):
        with patch.object(QMessageBox, "information") as information:
            tab._on_update_check_finished(UpdateCheckResult())
        assert information.call_args.args[1] == tr("dialog_no_updates")
        assert config_manager.get_config().last_update_check

    def test_an_available_update_opens_the_dialog(self, tab, monkeypatch):
        import src.ui.update_dialog as ud

        dialog = MagicMock()
        factory = MagicMock(return_value=dialog)
        monkeypatch.setattr(ud, "UpdateDialog", factory)
        info = {"version": "9.9.9"}
        tab._on_update_check_finished(UpdateCheckResult(update_available=True, release_info=info))
        factory.assert_called_once_with(info, tab, tab.config_manager)
        dialog.exec.assert_called_once()


class TestTheme:
    def test_choosing_a_theme_applies_and_saves_it(self, tab, config_manager, theme):
        tab.theme_combo.setCurrentIndex(1 - tab.theme_combo.currentIndex())
        theme.apply_theme.assert_called_once()
        assert config_manager.get_config().theme == tab.theme_combo.currentData()

    def test_the_toggle_flips_the_combo(self, tab, theme):
        before = tab.theme_combo.currentIndex()
        tab._toggle_theme()
        assert tab.theme_combo.currentIndex() == 1 - before

    def test_an_unchanged_mode_is_not_applied_again(self, tab, theme):
        mode = st_module.ThemeMode.from_value(tab.theme_combo.currentData())
        theme.get_current_mode.return_value = mode
        theme.apply_theme.reset_mock()
        tab._apply_theme(mode.value)
        theme.apply_theme.assert_not_called()


class TestPaths:
    def test_copy_path_fills_the_clipboard_and_the_status_bar(self, tab, monkeypatch):
        shown = []
        monkeypatch.setattr(st_module, "show_status", lambda widget, text: shown.append(text))
        tab._copy_path("/some/folder")
        assert QApplication.clipboard().text() == "/some/folder"
        assert shown == [tr("msg_path_copied")]

    def test_open_folder_creates_it_and_opens_it(self, tab, tmp_path, monkeypatch):
        opened = []
        monkeypatch.setattr(st_module.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
        folder = tmp_path / "new" / "folder"
        tab._open_folder(folder)
        assert folder.is_dir()
        # Qt returns forward slashes on Windows; compare as paths, not strings.
        assert [Path(p) for p in opened] == [folder]

    def test_open_folder_survives_a_folder_that_cannot_be_made(self, tab, tmp_path, monkeypatch):
        blocker = tmp_path / "file"
        blocker.write_text("x")
        monkeypatch.setattr(st_module.QDesktopServices, "openUrl", lambda url: False)
        tab._open_folder(blocker / "sub")
        assert not (blocker / "sub").exists()


class TestTextSize:
    def test_choosing_a_size_applies_and_saves_it(self, tab, config_manager, theme):
        tab.text_size_combo.setCurrentIndex(tab.text_size_combo.findData(130))
        theme.set_text_scale.assert_called_once_with(130)
        assert config_manager.get_config().text_scale == 130

    def test_the_combo_shows_the_saved_size(self, qtbot, config_manager):
        config_manager.update_config(text_scale=150)
        widget = SettingsTab(config_manager)
        qtbot.addWidget(widget)
        assert widget.text_size_combo.currentData() == 150
