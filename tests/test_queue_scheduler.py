"""
Tests for the scheduled queue start ("Start at...").

The scheduler gets a fake clock, so no test waits for real time. The timer
is driven by calling check_now() directly. Covers the time rules (today or
tomorrow), pause and start, cancel, a manual Start before the time, a clock
that jumps (sleep), the Queue tab line, the activity log, the close
question and the Hebrew text. No network: the queue holds made-up tasks and
stays paused or has no free slot.
"""

from datetime import datetime, time, timedelta
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QMessageBox

import src.backend.history_manager as hm_module
import src.ui.main_window as mw_module
from src.backend.config_manager import ConfigManager
from src.backend.queue_manager import QueueManager
from src.backend.queue_scheduler import QueueScheduler
from src.models.download_task import DownloadTask
from src.ui.display_format import strip_isolates
from src.ui.queue_tab import QueueTab
from src.ui.start_at_dialog import StartAtDialog
from src.utils.translations import get_translation_manager, tr


@pytest.fixture(autouse=True)
def force_english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


class FakeClock:
    """A settable wall clock."""

    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


@pytest.fixture
def clock():
    return FakeClock(datetime(2026, 12, 18, 22, 30, 0))


@pytest.fixture
def queue_manager():
    """An in-memory queue. Start and resume are spied on, so no download runs."""
    manager = QueueManager(max_concurrent=3)
    manager.start_queue = MagicMock()
    manager._fill_slots = MagicMock()
    return manager


@pytest.fixture
def scheduler(qtbot, queue_manager, clock):
    return QueueScheduler(queue_manager, now_fn=clock)


def make_task(i: int = 0) -> DownloadTask:
    return DownloadTask(
        url=f"https://youtube.com.example.net/watch?v=madeup{i}", output_directory="/tmp/downloads", quality="1080p"
    )


class TestNextOccurrence:
    def test_later_today(self):
        now = datetime(2026, 12, 18, 22, 30)
        assert QueueScheduler.next_occurrence(time(23, 15), now) == datetime(2026, 12, 18, 23, 15)

    def test_passed_time_is_tomorrow(self):
        now = datetime(2026, 12, 18, 22, 30)
        assert QueueScheduler.next_occurrence(time(2, 0), now) == datetime(2026, 12, 19, 2, 0)

    def test_current_minute_counts_as_passed(self):
        now = datetime(2026, 12, 18, 22, 30, 0)
        assert QueueScheduler.next_occurrence(time(22, 30), now) == datetime(2026, 12, 19, 22, 30)

    def test_across_month_and_year_end(self):
        now = datetime(2026, 12, 31, 23, 50)
        assert QueueScheduler.next_occurrence(time(1, 0), now) == datetime(2027, 1, 1, 1, 0)


class TestScheduler:
    def test_schedule_pauses_running_queue(self, scheduler, queue_manager):
        assert queue_manager.is_paused is False
        target = scheduler.schedule_at(time(2, 0))

        assert target == datetime(2026, 12, 19, 2, 0)
        assert scheduler.is_scheduled
        assert scheduler.is_tomorrow()
        assert queue_manager.is_paused is True

    def test_new_task_waits_until_the_time(self, scheduler, queue_manager):
        scheduler.schedule_at(time(2, 0))
        queue_manager._fill_slots.reset_mock()
        with patch.object(queue_manager, "_try_start_next") as try_start:
            queue_manager.add_task(make_task())
        try_start.assert_not_called()

    def test_not_yet_does_nothing(self, scheduler, queue_manager, clock):
        scheduler.schedule_at(time(23, 0))
        clock.advance(minutes=29)
        scheduler.check_now()
        assert scheduler.is_scheduled
        assert queue_manager.is_paused
        queue_manager.start_queue.assert_not_called()

    def test_time_reached_starts_queue(self, qtbot, scheduler, queue_manager, clock):
        scheduler.schedule_at(time(23, 0))
        clock.advance(minutes=30)
        with qtbot.waitSignal(scheduler.schedule_started):
            scheduler.check_now()

        assert not scheduler.is_scheduled
        assert queue_manager.is_paused is False
        queue_manager.start_queue.assert_called_once()

    def test_start_does_not_count_as_manual_cancel(self, scheduler, clock):
        cancelled = MagicMock()
        scheduler.schedule_cancelled.connect(cancelled)
        scheduler.schedule_at(time(23, 0))
        clock.advance(hours=1)
        scheduler.check_now()
        cancelled.assert_not_called()

    def test_clock_jump_after_sleep_starts_at_next_check(self, scheduler, queue_manager, clock):
        """The computer slept past the time: the first check after waking starts the queue."""
        scheduler.schedule_at(time(2, 0))
        clock.advance(hours=9)
        scheduler.check_now()
        assert queue_manager.is_paused is False
        queue_manager.start_queue.assert_called_once()

    def test_clock_set_back_keeps_waiting(self, scheduler, queue_manager, clock):
        scheduler.schedule_at(time(23, 0))
        clock.advance(hours=-3)
        scheduler.check_now()
        assert scheduler.is_scheduled
        assert queue_manager.is_paused

    def test_timer_checks_at_most_every_interval(self, scheduler, clock):
        scheduler.schedule_at(time(2, 0))
        assert scheduler._timer.isActive()
        assert scheduler._timer.interval() == QueueScheduler.CHECK_INTERVAL_MS

    def test_timer_shortens_near_the_time(self, scheduler, clock):
        scheduler.schedule_at(time(22, 31))
        clock.advance(seconds=50)
        scheduler.check_now()
        assert 0 < scheduler._timer.interval() <= 10_050

    def test_cancel_keeps_queue_paused(self, qtbot, scheduler, queue_manager):
        scheduler.schedule_at(time(2, 0))
        with qtbot.waitSignal(scheduler.schedule_cancelled):
            assert scheduler.cancel() is True
        assert not scheduler.is_scheduled
        assert not scheduler._timer.isActive()
        assert queue_manager.is_paused

    def test_cancel_without_schedule(self, scheduler):
        assert scheduler.cancel() is False

    def test_manual_start_cancels_schedule(self, qtbot, scheduler, queue_manager):
        scheduler.schedule_at(time(2, 0))
        with qtbot.waitSignal(scheduler.schedule_cancelled):
            queue_manager.resume_queue()
        assert not scheduler.is_scheduled

    def test_new_time_replaces_old(self, scheduler):
        scheduler.schedule_at(time(2, 0))
        scheduler.schedule_at(time(23, 45))
        assert scheduler.scheduled_for == datetime(2026, 12, 18, 23, 45)
        assert not scheduler.is_tomorrow()

    def test_stop_is_silent(self, scheduler):
        cancelled = MagicMock()
        scheduler.schedule_cancelled.connect(cancelled)
        scheduler.schedule_at(time(2, 0))
        scheduler.stop()
        assert not scheduler.is_scheduled
        cancelled.assert_not_called()

    def test_tomorrow_becomes_today_after_midnight(self, scheduler, clock):
        scheduler.schedule_at(time(2, 0))
        clock.advance(hours=2)
        assert not scheduler.is_tomorrow()

    def test_schedule_is_not_saved_but_paused_state_is(self, qtbot, tmp_path, clock):
        """After a restart the schedule is gone and the queue stays paused."""
        path = tmp_path / "queue.json"
        manager = QueueManager(max_concurrent=3, persist_path=path)
        manager._fill_slots = MagicMock()
        manager.load_queue()
        manager.add_task(make_task())
        QueueScheduler(manager, now_fn=clock).schedule_at(time(2, 0))
        manager.flush_save()

        restarted = QueueManager(max_concurrent=3, persist_path=path)
        restarted._fill_slots = MagicMock()
        assert restarted.load_queue() == 1
        assert restarted.is_paused
        assert "schedule" not in path.read_text(encoding="utf-8")

    def test_real_timer_fires_check_now(self, qtbot, scheduler, queue_manager, clock):
        """The QTimer itself calls check_now(); no test calls it by hand."""
        scheduler.CHECK_INTERVAL_MS = 20
        scheduler.schedule_at(time(2, 0))
        clock.advance(hours=4)
        qtbot.waitUntil(lambda: not scheduler.is_scheduled, timeout=3000)
        assert queue_manager.is_paused is False
        queue_manager.start_queue.assert_called_once()

    def test_schedule_keeps_start_now_tasks(self, scheduler, queue_manager):
        """A Download-button task waiting for a slot still starts at the next free slot."""
        task = make_task()
        with patch.object(queue_manager, "_try_start_next"):
            queue_manager.add_task(task, start_now=True)
        scheduler.schedule_at(time(2, 0))
        assert queue_manager.is_start_now(task)

    def test_plain_pause_still_drops_start_now(self, queue_manager):
        task = make_task()
        with patch.object(queue_manager, "_try_start_next"):
            queue_manager.add_task(task, start_now=True)
        queue_manager.pause_queue()
        assert not queue_manager.is_start_now(task)

    def test_suspend_holds_the_start(self, scheduler, queue_manager, clock):
        scheduler.schedule_at(time(23, 0))
        scheduler.suspend()
        assert not scheduler._timer.isActive()
        assert scheduler.is_scheduled
        clock.advance(hours=1)
        scheduler.resume()
        assert queue_manager.is_paused is False
        queue_manager.start_queue.assert_called_once()

    def test_resume_before_the_time_rearms(self, scheduler):
        scheduler.schedule_at(time(23, 0))
        scheduler.suspend()
        scheduler.resume()
        assert scheduler.is_scheduled
        assert scheduler._timer.isActive()


class TestQueueTab:
    @pytest.fixture
    def tab(self, qtbot, queue_manager, clock):
        scheduler = QueueScheduler(queue_manager, now_fn=clock)
        tab = QueueTab(queue_manager, scheduler=scheduler)
        qtbot.addWidget(tab)
        return tab

    def test_line_hidden_without_schedule(self, tab):
        assert tab.schedule_bar.isHidden()
        assert tab.schedule_text() == ""

    def test_start_at_button_schedules(self, tab, queue_manager):
        tab._ask_start_time = MagicMock(return_value=time(23, 0))
        tab.start_at_button.click()

        assert not tab.schedule_bar.isHidden()
        assert strip_isolates(tab.schedule_label.text()) == "Queue starts at 23:00"
        assert queue_manager.is_paused
        assert tab.start_button.isEnabled()

    def test_tomorrow_text(self, tab):
        tab.scheduler.schedule_at(time(2, 0))
        assert strip_isolates(tab.schedule_label.text()) == "Queue starts tomorrow at 02:00"

    def test_dialog_cancel_changes_nothing(self, tab):
        tab._ask_start_time = MagicMock(return_value=None)
        tab.start_at_button.click()
        assert not tab.scheduler.is_scheduled

    def test_dialog_starts_with_current_schedule(self, tab):
        tab.scheduler.schedule_at(time(2, 0))
        tab._ask_start_time = MagicMock(return_value=None)
        tab.start_at_button.click()
        tab._ask_start_time.assert_called_once_with(time(2, 0))

    def test_cancel_button(self, tab, queue_manager):
        tab.scheduler.schedule_at(time(2, 0))
        tab.cancel_schedule_button.click()
        assert not tab.scheduler.is_scheduled
        assert tab.schedule_bar.isHidden()
        assert queue_manager.is_paused

    def test_start_button_cancels_schedule(self, tab, queue_manager):
        tab.scheduler.schedule_at(time(2, 0))
        tab.start_button.click()
        assert not tab.scheduler.is_scheduled
        assert tab.schedule_bar.isHidden()
        assert queue_manager.is_paused is False

    def test_line_hides_when_the_time_comes(self, tab, clock):
        tab.scheduler.schedule_at(time(23, 0))
        clock.advance(hours=1)
        tab.scheduler.check_now()
        assert tab.schedule_bar.isHidden()
        assert tab.pause_button.isEnabled()

    def test_tooltip_says_app_must_stay_open(self, tab):
        assert "must stay open" in tab.start_at_button.toolTip()
        assert "not saved" in tab.start_at_button.toolTip()

    @pytest.mark.parametrize("language", ["en", "he"])
    def test_texts_name_the_real_buttons(self, language):
        """The tooltip and the hint use the labels of the two Download tab buttons."""
        get_translation_manager().set_language(language)
        for key in ("tooltip_start_at", "hint_start_at"):
            text = tr(key)
            assert f'"{tr("button_add_to_queue_short")}"' in text
            assert f'"{tr("button_download")}"' in text

    @staticmethod
    def _with_active_download(queue_manager):
        stats = queue_manager.get_queue_statistics()
        queue_manager.get_queue_statistics = MagicMock(return_value={**stats, "active": 1})

    def test_stop_all_cancels_schedule(self, tab, queue_manager):
        cancelled = MagicMock()
        tab.scheduler.schedule_cancelled.connect(cancelled)
        tab.scheduler.schedule_at(time(2, 0))
        self._with_active_download(queue_manager)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            tab._on_stop_clicked()
        assert not tab.scheduler.is_scheduled
        assert tab.schedule_bar.isHidden()
        cancelled.assert_called_once()

    def test_no_start_while_stop_all_question_is_open(self, tab, queue_manager, clock):
        tab.scheduler.schedule_at(time(23, 0))
        self._with_active_download(queue_manager)

        def answer_no(*_args):
            # The time passes while the box is open: nothing may start yet.
            assert not tab.scheduler._timer.isActive()
            clock.advance(hours=1)
            return QMessageBox.No

        with patch.object(QMessageBox, "question", side_effect=answer_no):
            tab._on_stop_clicked()
        # After No, the passed time starts the queue at once.
        assert not tab.scheduler.is_scheduled
        assert queue_manager.is_paused is False
        queue_manager.start_queue.assert_called_once()


class TestDialog:
    def test_selected_time(self, qtbot):
        dialog = StartAtDialog(initial=time(2, 30))
        qtbot.addWidget(dialog)
        assert dialog.selected_time() == time(2, 30)
        assert dialog.time_edit.displayFormat() == "HH:mm"

    def test_default_is_a_full_hour(self, qtbot):
        dialog = StartAtDialog()
        qtbot.addWidget(dialog)
        assert dialog.selected_time().minute == 0


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch, clock):
    monkeypatch.setattr(mw_module, "APP_DATA_DIR", tmp_path)
    monkeypatch.setattr(hm_module, "APP_DATA_DIR", tmp_path)
    monkeypatch.setattr(mw_module.QApplication, "quit", MagicMock())
    config = ConfigManager(config_path=tmp_path / "config.json")
    config.load_config()
    config.update_config(output_directory=str(tmp_path))
    # Not qtbot.addWidget: qtbot closes its widgets before this fixture ends,
    # and a close with a pending schedule would show a real question.
    win = mw_module.MainWindow(config)
    win.queue_scheduler._now = clock
    win.queue_manager.shutdown = MagicMock()
    yield win
    # No pending schedule or download, so the teardown close asks nothing.
    win.queue_scheduler.stop()
    win.queue_manager.workers.clear()
    win.close()
    win.notification_manager.hide_tray_icon()
    win.deleteLater()


class TestMainWindow:
    def test_activity_log(self, window, clock):
        log = window.download_tab.log_widget
        window.queue_scheduler.schedule_at(time(2, 0))
        assert "The queue starts tomorrow at 02:00" in strip_isolates(log.toPlainText())
        window.queue_scheduler.cancel()
        assert tr("log_schedule_cancelled") in log.toPlainText()
        window.queue_scheduler.schedule_at(time(23, 0))
        assert "The queue starts at 23:00" in strip_isolates(log.toPlainText())
        clock.advance(hours=1)
        window.queue_manager.start_queue = MagicMock()
        window.queue_scheduler.check_now()
        assert tr("log_schedule_started") in log.toPlainText()

    def test_no_question_without_schedule_or_downloads(self, window):
        assert window._close_question() is None

    def test_close_asks_with_pending_schedule(self, window):
        window.queue_scheduler.schedule_at(time(2, 0))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as question:
            assert window.close() is False
        question.assert_called_once()
        assert "02:00" in strip_isolates(question.call_args.args[2])
        assert window.queue_scheduler.is_scheduled
        window.queue_manager.shutdown.assert_not_called()

    def test_stop_all_logs_cancelled_schedule(self, window):
        window.queue_scheduler.schedule_at(time(2, 0))
        window.queue_tab._on_stop_clicked()  # no running download: no question
        assert tr("log_schedule_cancelled") in window.download_tab.log_widget.toPlainText()
        assert window.queue_tab.schedule_bar.isHidden()

    def test_no_start_while_quit_question_is_open(self, window, clock):
        window.queue_manager.start_queue = MagicMock()
        window.queue_scheduler.schedule_at(time(23, 0))

        def answer(*_args):
            assert not window.queue_scheduler._timer.isActive()
            clock.advance(hours=1)
            window.queue_manager.start_queue.assert_not_called()
            return QMessageBox.No

        with patch.object(QMessageBox, "question", side_effect=answer):
            assert window.close() is False
        # No: the app keeps running and the passed time starts the queue.
        window.queue_manager.start_queue.assert_called_once()
        assert not window.queue_scheduler.is_scheduled

    def test_close_yes_does_not_start_queue(self, window, clock):
        window.queue_manager.start_queue = MagicMock()
        window.queue_scheduler.schedule_at(time(23, 0))

        def answer(*_args):
            clock.advance(hours=1)
            return QMessageBox.Yes

        with patch.object(QMessageBox, "question", side_effect=answer):
            assert window.close() is True
        window.queue_manager.start_queue.assert_not_called()
        assert not window.queue_scheduler.is_scheduled

    def test_close_yes_stops_schedule(self, window):
        window.queue_scheduler.schedule_at(time(2, 0))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            assert window.close() is True
        assert not window.queue_scheduler.is_scheduled
        window.queue_manager.shutdown.assert_called_once()

    def test_one_question_for_downloads_and_schedule(self, window):
        window.queue_scheduler.schedule_at(time(2, 0))
        window.queue_manager.workers[1] = MagicMock()
        title, message = window._close_question()
        window.queue_manager.workers.clear()
        assert title == tr("dialog_download_in_progress")
        assert tr("msg_download_in_progress_exit") in message
        assert "02:00" in strip_isolates(message)

    def test_hebrew_texts(self, window):
        get_translation_manager().set_language("he")
        window.queue_scheduler.schedule_at(time(2, 0))
        text = strip_isolates(window.queue_tab.schedule_text())
        assert text == "התור יתחיל מחר בשעה 02:00"
        title, message = window._close_question()
        for value in (title, message, tr("tooltip_start_at"), tr("hint_start_at")):
            assert chr(0x2013) not in value
            assert chr(0x2014) not in value
            assert not any("a" <= c.lower() <= "z" for c in value)
