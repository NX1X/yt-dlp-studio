"""
Tests for the Queue tab actions that are not in ``test_queue_tab.py``: the
open-file and open-folder failure paths, the clear buttons and double-click.

The file manager and the message boxes are replaced with mocks. The queue is
paused, so no download starts.
"""

from unittest.mock import patch

import pytest

from src.backend.queue_manager import QueueManager
from src.models.download_task import DownloadTask, TaskStatus
from src.ui import queue_tab as qt_module
from src.ui.queue_tab import QueueTab
from src.utils.translations import get_translation_manager, tr

URL = "https://www.youtube.com.example.net/watch?v=queue000001"


@pytest.fixture(autouse=True)
def force_english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


@pytest.fixture
def queue_manager():
    manager = QueueManager(max_concurrent=3)
    manager.pause_queue()
    return manager


@pytest.fixture
def queue_tab(qtbot, queue_manager):
    tab = QueueTab(queue_manager)
    qtbot.addWidget(tab)
    return tab


def _task(folder, status=TaskStatus.COMPLETED, filename="clip.mp4", i=0):
    task = DownloadTask(url=f"{URL}{i}", output_directory=str(folder), quality="720p (HD)")
    task.status = status
    task.filename = filename
    return task


def _add(queue_manager, *tasks):
    for task in tasks:
        queue_manager.add_task(task)
    queue_manager.queue_updated.emit()


class TestOpenFile:
    def test_only_finished_tasks_open(self, queue_tab, tmp_path):
        task = _task(tmp_path, status=TaskStatus.PENDING)
        with patch.object(qt_module, "open_local_path") as opener:
            queue_tab._open_file_of(task)
            queue_tab._open_file_of(None)
        opener.assert_not_called()

    def test_unknown_file_name_warns(self, queue_tab, tmp_path):
        task = _task(tmp_path, filename="")
        with patch.object(qt_module.QMessageBox, "warning") as warning:
            queue_tab._open_file_of(task)
        assert warning.call_args.args[2] == tr("msg_file_path_unknown")

    def test_file_manager_failure_is_reported(self, queue_tab, tmp_path):
        (tmp_path / "clip.mp4").write_bytes(b"x")
        task = _task(tmp_path)
        with (
            patch.object(qt_module, "open_local_path", return_value=False),
            patch.object(qt_module.QMessageBox, "critical") as critical,
        ):
            queue_tab._open_file_of(task)
        assert critical.call_args.args[2] == tr("msg_failed_open_file")


class TestOpenFolder:
    def test_none_does_nothing(self, queue_tab):
        with patch.object(qt_module, "open_local_path") as opener:
            queue_tab._open_folder_of(None)
        opener.assert_not_called()

    def test_missing_folder_warns(self, queue_tab, tmp_path):
        task = _task(tmp_path / "gone")
        with (
            patch.object(qt_module, "open_local_path") as opener,
            patch.object(qt_module.QMessageBox, "warning") as warning,
        ):
            queue_tab._open_folder_of(task)
        opener.assert_not_called()
        assert warning.call_args.args[1] == tr("msg_dir_not_found")

    def test_file_manager_failure_is_reported(self, queue_tab, tmp_path):
        task = _task(tmp_path)
        with (
            patch.object(qt_module, "open_local_path", return_value=False),
            patch.object(qt_module.QMessageBox, "critical") as critical,
        ):
            queue_tab._open_folder_of(task)
        assert critical.call_args.args[2] == tr("msg_failed_open_dir")

    def test_automatic_subfolder_is_opened_when_it_exists(self, queue_tab, tmp_path):
        (tmp_path / "Site").mkdir()
        task = _task(tmp_path, filename="Site/clip.mp4")
        with patch.object(qt_module, "open_local_path", return_value=True) as opener:
            queue_tab._open_folder_of(task)
        opener.assert_called_once_with(str(tmp_path / "Site"))


class TestDoubleClick:
    def test_completed_row_opens_the_file(self, queue_tab, queue_manager, tmp_path):
        _add(queue_manager, _task(tmp_path))
        with patch.object(queue_tab, "_open_file_of") as open_file:
            queue_tab._on_row_double_clicked(0, 0)
        open_file.assert_called_once()

    def test_waiting_row_does_nothing(self, queue_tab, queue_manager, tmp_path):
        _add(queue_manager, _task(tmp_path, status=TaskStatus.PENDING))
        with (
            patch.object(queue_tab, "_open_file_of") as open_file,
            patch.object(queue_tab, "_show_error_of") as show_error,
        ):
            queue_tab._on_row_double_clicked(0, 0)
        open_file.assert_not_called()
        show_error.assert_not_called()

    def test_row_outside_the_queue_does_nothing(self, queue_tab, queue_manager, tmp_path):
        _add(queue_manager, _task(tmp_path))
        with patch.object(queue_tab, "_open_file_of") as open_file:
            queue_tab._on_row_double_clicked(7, 0)
            queue_tab._on_row_double_clicked(-1, 0)
        open_file.assert_not_called()


class TestClearButtons:
    def test_clear_completed_keeps_the_other_tasks(self, queue_tab, queue_manager, tmp_path):
        _add(
            queue_manager,
            _task(tmp_path, i=0),
            _task(tmp_path, status=TaskStatus.ERROR, i=1),
            _task(tmp_path, status=TaskStatus.PENDING, i=2),
        )
        queue_tab._on_clear_completed_clicked()
        assert [t.status for t in queue_manager.get_all_tasks()] == [TaskStatus.ERROR, TaskStatus.PENDING]

    def test_clear_failed_keeps_the_other_tasks(self, queue_tab, queue_manager, tmp_path):
        _add(
            queue_manager,
            _task(tmp_path, i=0),
            _task(tmp_path, status=TaskStatus.ERROR, i=1),
        )
        queue_tab._on_clear_failed_clicked()
        assert [t.status for t in queue_manager.get_all_tasks()] == [TaskStatus.COMPLETED]

    def test_clear_cancelled_removes_only_cancelled(self, queue_tab, queue_manager, tmp_path):
        _add(
            queue_manager,
            _task(tmp_path, status=TaskStatus.CANCELLED, i=0),
            _task(tmp_path, status=TaskStatus.PENDING, i=1),
            _task(tmp_path, status=TaskStatus.CANCELLED, i=2),
        )
        queue_tab._on_clear_cancelled_clicked()
        assert [t.status for t in queue_manager.get_all_tasks()] == [TaskStatus.PENDING]

    def test_clear_with_nothing_to_clear_changes_nothing(self, queue_tab, queue_manager, tmp_path):
        _add(queue_manager, _task(tmp_path, status=TaskStatus.PENDING))
        queue_tab._on_clear_cancelled_clicked()
        queue_tab._on_clear_failed_clicked()
        queue_tab._on_clear_completed_clicked()
        assert len(queue_manager.get_all_tasks()) == 1


class TestSchedule:
    def test_cancelling_the_start_dialog_schedules_nothing(self, queue_tab):
        with (
            patch.object(queue_tab, "_ask_start_time", return_value=None),
            patch.object(queue_tab.scheduler, "schedule_at") as schedule,
        ):
            queue_tab._on_start_at_clicked()
        schedule.assert_not_called()

    def test_cancel_schedule_without_a_schedule_says_nothing(self, queue_tab):
        with patch.object(qt_module, "show_status") as status:
            queue_tab._on_cancel_schedule_clicked()
        status.assert_not_called()


class TestUrlTruncation:
    def test_short_link_is_kept(self):
        assert QueueTab._truncate_url("https://other.example.net/a") == "https://other.example.net/a"

    def test_long_link_is_cut_with_dots(self):
        url = "https://other.example.net/" + "a" * 100
        cut = QueueTab._truncate_url(url)
        assert len(cut) == 60
        assert cut.endswith("...")

    def test_exact_limit_is_kept(self):
        url = "x" * 60
        assert QueueTab._truncate_url(url) == url
