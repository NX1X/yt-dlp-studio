"""
Tests for the History tab row actions and their failure paths: open a file or
folder, double-click, export and clear.

The file manager, the file dialogs and the message boxes are replaced with
mocks. History is kept in ``tmp_path``.
"""

import os
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QMainWindow

import src.backend.history_manager as hm_module
from src.backend.history_manager import HistoryManager
from src.models.download_task import DownloadTask
from src.ui import history_tab as ht_module
from src.ui.history_tab import HistoryTab
from src.utils.translations import get_translation_manager, tr

URL = "https://www.youtube.com.example.net/watch?v=hist0000001"


@pytest.fixture(autouse=True)
def force_english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


@pytest.fixture
def downloads(tmp_path):
    folder = tmp_path / "downloads"
    folder.mkdir()
    return folder


def _add(manager, folder, *, status="completed", filename="clip.mp4"):
    task = DownloadTask(url=URL, output_directory=str(folder), quality="Best Quality")
    task.title = "Sample clip"
    task.filename = filename
    manager.add_download(task, status)
    return manager.history.entries[0]


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(hm_module, "APP_DATA_DIR", tmp_path)
    return HistoryManager()


def _tab(qtbot, manager):
    tab = HistoryTab(manager)
    win = QMainWindow()
    win.setCentralWidget(tab)
    qtbot.addWidget(win)
    tab._window = win
    return tab


class TestEntryFile:
    def test_no_filename_gives_no_path(self, manager, downloads):
        entry = _add(manager, downloads, status="failed", filename="")
        assert HistoryTab._entry_file(entry) == ""

    def test_path_is_folder_plus_name(self, manager, downloads):
        entry = _add(manager, downloads)
        assert HistoryTab._entry_file(entry) == str(downloads / "clip.mp4")

    def test_a_relative_name_with_a_subfolder_is_kept(self, manager, downloads):
        entry = _add(manager, downloads, filename="Site/clip.mp4")
        assert HistoryTab._entry_file(entry) == os.path.join(str(downloads), "Site/clip.mp4")

    def test_home_shortcut_in_the_folder_is_expanded(self, manager, downloads, monkeypatch):
        monkeypatch.setenv("HOME", str(downloads))
        monkeypatch.setenv("USERPROFILE", str(downloads))  # Windows expands ~ from USERPROFILE
        entry = _add(manager, downloads)
        entry.output_directory = "~"
        assert HistoryTab._entry_file(entry) == str(downloads / "clip.mp4")


class TestOpenFile:
    def test_existing_file_is_opened(self, qtbot, manager, downloads):
        (downloads / "clip.mp4").write_bytes(b"x")
        entry = _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with patch.object(ht_module, "open_local_path", return_value=True) as opener:
            tab._open_entry_file(entry)
        opener.assert_called_once_with(str(downloads / "clip.mp4"))

    def test_missing_file_warns_and_opens_nothing(self, qtbot, manager, downloads):
        entry = _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with (
            patch.object(ht_module, "open_local_path") as opener,
            patch.object(ht_module.QMessageBox, "warning") as warning,
        ):
            tab._open_entry_file(entry)
        opener.assert_not_called()
        assert warning.call_args.args[1] == tr("msg_file_not_found")

    def test_file_manager_failure_is_reported(self, qtbot, manager, downloads):
        (downloads / "clip.mp4").write_bytes(b"x")
        entry = _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with (
            patch.object(ht_module, "open_local_path", return_value=False),
            patch.object(ht_module.QMessageBox, "critical") as critical,
        ):
            tab._open_entry_file(entry)
        assert critical.call_args.args[2] == tr("msg_failed_open_file")


class TestOpenFolder:
    def test_opens_the_download_folder(self, qtbot, manager, downloads):
        entry = _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with patch.object(ht_module, "open_local_path", return_value=True) as opener:
            tab._open_entry_folder(entry)
        opener.assert_called_once_with(str(downloads))

    def test_opens_the_subfolder_of_the_file_when_it_exists(self, qtbot, manager, downloads):
        (downloads / "Site").mkdir()
        entry = _add(manager, downloads, filename="Site/clip.mp4")
        tab = _tab(qtbot, manager)
        with patch.object(ht_module, "open_local_path", return_value=True) as opener:
            tab._open_entry_folder(entry)
        opener.assert_called_once_with(str(downloads / "Site"))

    def test_missing_subfolder_falls_back_to_the_download_folder(self, qtbot, manager, downloads):
        entry = _add(manager, downloads, filename="Gone/clip.mp4")
        tab = _tab(qtbot, manager)
        with patch.object(ht_module, "open_local_path", return_value=True) as opener:
            tab._open_entry_folder(entry)
        opener.assert_called_once_with(str(downloads))

    def test_missing_folder_warns(self, qtbot, manager, downloads):
        entry = _add(manager, downloads)
        entry.output_directory = str(downloads / "gone")
        tab = _tab(qtbot, manager)
        with (
            patch.object(ht_module, "open_local_path") as opener,
            patch.object(ht_module.QMessageBox, "warning") as warning,
        ):
            tab._open_entry_folder(entry)
        opener.assert_not_called()
        assert warning.call_args.args[1] == tr("msg_dir_not_found")

    def test_file_manager_failure_is_reported(self, qtbot, manager, downloads):
        entry = _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with (
            patch.object(ht_module, "open_local_path", return_value=False),
            patch.object(ht_module.QMessageBox, "critical") as critical,
        ):
            tab._open_entry_folder(entry)
        assert critical.call_args.args[2] == tr("msg_failed_open_dir")


class TestRowGestures:
    def test_double_click_on_a_failed_row_downloads_again(self, qtbot, manager, downloads):
        _add(manager, downloads, status="failed", filename="")
        tab = _tab(qtbot, manager)
        with qtbot.waitSignal(tab.download_again_requested) as signal:
            tab._on_row_double_clicked(0, 0)
        assert signal.args == [URL]

    def test_double_click_on_a_completed_row_opens_the_file(self, qtbot, manager, downloads):
        _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with (
            patch.object(tab, "_open_entry_file") as open_file,
            qtbot.assertNotEmitted(tab.download_again_requested),
        ):
            tab._on_row_double_clicked(0, 0)
        open_file.assert_called_once()

    def test_double_click_outside_the_rows_does_nothing(self, qtbot, manager, downloads):
        _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with qtbot.assertNotEmitted(tab.download_again_requested):
            tab._on_row_double_clicked(99, 0)

    def test_menu_for_a_missing_row_has_everything_disabled(self, qtbot, manager):
        tab = _tab(qtbot, manager)
        menu = tab.build_context_menu(5)
        assert [a.isEnabled() for a in menu.actions() if a.objectName()] == [False] * 5

    def test_right_click_below_the_rows_opens_no_menu(self, qtbot, manager, downloads):
        from PySide6.QtCore import QPoint

        _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with patch.object(tab, "build_context_menu") as build:
            tab._show_context_menu(QPoint(5, 5000))
        build.assert_not_called()

    def test_none_entries_are_ignored(self, qtbot, manager):
        tab = _tab(qtbot, manager)
        tab._copy_entry_link(None)
        tab._download_again(None)
        tab._remove_entry(None)
        with patch.object(ht_module.QMessageBox, "warning") as warning:
            tab._open_entry_file(None)
        warning.assert_called_once()  # no file: the same "not found" message
        assert tab.history_table.rowCount() == 0


class TestExportAndClear:
    def test_cancelled_export_writes_nothing(self, qtbot, manager, downloads):
        _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with (
            patch.object(ht_module.QFileDialog, "getSaveFileName", return_value=("", "")),
            patch.object(manager, "export_to_csv") as export,
        ):
            tab._export_csv()
        export.assert_not_called()

    def test_failed_export_shows_an_error(self, qtbot, manager, downloads):
        _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with (
            patch.object(ht_module.QFileDialog, "getSaveFileName", return_value=("/nowhere/out.csv", "")),
            patch.object(manager, "export_to_csv", return_value=False),
            patch.object(ht_module.QMessageBox, "critical") as critical,
        ):
            tab._export_csv()
        assert critical.call_args.args[2] == tr("msg_export_failed")

    def test_export_writes_a_csv_with_the_link(self, qtbot, manager, downloads, tmp_path):
        _add(manager, downloads)
        tab = _tab(qtbot, manager)
        target = tmp_path / "out.csv"
        with patch.object(ht_module.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            tab._export_csv()
        assert URL in target.read_text(encoding="utf-8")

    def test_clear_one_status_asks_and_keeps_the_others(self, qtbot, manager, downloads):
        _add(manager, downloads, status="failed", filename="")
        _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with patch.object(ht_module.QMessageBox, "question", return_value=ht_module.QMessageBox.Yes):
            tab._clear_history("failed")
        assert [e.status for e in manager.history.entries] == ["completed"]
        assert tab.history_table.rowCount() == 1

    def test_clear_answered_no_keeps_everything(self, qtbot, manager, downloads):
        _add(manager, downloads)
        tab = _tab(qtbot, manager)
        with patch.object(ht_module.QMessageBox, "question", return_value=ht_module.QMessageBox.No):
            tab._clear_history("completed")
        assert len(manager.history.entries) == 1


class TestOpenDownloadsFolder:
    def _tab_with_config(self, qtbot, manager, folder):
        class _Config:
            def __init__(self, directory):
                self.output_directory = directory

        class _Manager:
            def get_config(self):
                return _Config(str(folder))

        tab = _tab(qtbot, manager)
        tab.config_manager = _Manager()
        return tab

    def test_missing_folder_warns(self, qtbot, manager, tmp_path):
        tab = self._tab_with_config(qtbot, manager, tmp_path / "gone")
        with (
            patch.object(ht_module, "open_local_path") as opener,
            patch.object(ht_module.QMessageBox, "warning") as warning,
        ):
            tab._open_download_directory()
        opener.assert_not_called()
        assert warning.call_args.args[1] == tr("msg_dir_not_found")

    def test_file_manager_failure_is_reported(self, qtbot, manager, downloads):
        tab = self._tab_with_config(qtbot, manager, downloads)
        with (
            patch.object(ht_module, "open_local_path", return_value=False),
            patch.object(ht_module.QMessageBox, "critical") as critical,
        ):
            tab._open_download_directory()
        assert critical.call_args.args[2] == tr("msg_failed_open_dir")
