"""
Checks monitored channels and playlists on a timer.

Same pattern as ``QueueScheduler``: a timer wakes up every
``TICK_MS`` and looks at the wall clock. Each monitor is due when its
interval has passed since its last check. A long single-shot timer would
miss the time after a sleep or a clock change, so there is none.

Rules:

- Checks run only while the app runs (window or tray). Nothing runs in the
  background after Quit, and there is no service or autostart.
- One check at a time. A check is one flat yt-dlp listing in a worker thread,
  so the window never waits for the network. A watchdog gives up after
  ``CHECK_TIMEOUT_MS``: the monitor shows an error and the next one may start.
  The late thread result is dropped.
- New videos go to the queue as normal tasks. They follow the paused state
  and the scheduled start of the queue.
- A failed check sets an error text on that monitor and logs a warning. It
  never raises into the GUI.

All methods run on the GUI thread. Results come back by signal.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from ..utils.logger import get_logger
from ..utils.translations import tr, tr_count
from .channel_monitor import (
    CheckResult,
    FeedEntry,
    Monitor,
    MonitorStore,
    apply_entries,
    is_due,
    next_check_time,
    parse_time,
    record_failure,
    task_for_entry,
    utc_now,
)
from .channel_monitor_fetcher import Extractor, FetchError, fetch_entries
from .download_presets import DownloadPreset, load_presets

logger = get_logger()

# Callback of a runner: (result, error text or None)
Done = Callable[[Any, "str | None"], None]
# Runs a function off the GUI thread and calls Done on the GUI thread.
Runner = Callable[[Callable[[], Any], Done], None]


class _CheckThread(QThread):
    """Runs one function and reports the result by signal (queued to the GUI thread)."""

    finished_with = Signal(object, object)

    def __init__(self, function: Callable[[], Any], parent=None):
        super().__init__(parent)
        self._function = function
        self.done: Done | None = None

    def run(self) -> None:
        try:
            self.finished_with.emit(self._function(), None)
        except FetchError as error:
            self.finished_with.emit(None, str(error))
        except Exception as error:
            logger.warning(f"Monitor check crashed: {type(error).__name__}")
            self.finished_with.emit(None, str(error) or type(error).__name__)


class ChannelMonitorManager(QObject):
    """
    Owns the monitors, the timer and the checks.

    Signals:
        monitors_changed(): the list or a monitor changed (for the dialog)
        check_started(str): a check of this monitor id began
        check_finished(str, int): a check ended; the number of videos queued
            (0 after an error, see the monitor's ``last_error``)
        message(str, bool): a short text for the status bar or log and
            whether it is a warning
    """

    monitors_changed = Signal()
    check_started = Signal(str)
    check_finished = Signal(str, int)
    message = Signal(str, bool)

    # Longest time between two looks at the clock, in milliseconds
    TICK_MS = 30_000
    # Longest time one check may take, in milliseconds
    CHECK_TIMEOUT_MS = 180_000

    def __init__(
        self,
        queue_manager,
        config_manager,
        store: MonitorStore | None = None,
        extractor: Extractor | None = None,
        now_fn: Callable[[], datetime] | None = None,
        runner: Runner | None = None,
        parent=None,
    ):
        """
        Args:
            queue_manager: QueueManager that gets the new tasks
            config_manager: ConfigManager (interval, presets, download folder)
            store: MonitorStore (default: monitors.json in the data folder)
            extractor: Function that lists a URL (tests inject a fake)
            now_fn: Returns the current time, aware (tests inject a fake clock)
            runner: Runs the listing off the GUI thread (default: a QThread)
            parent: Qt parent
        """
        super().__init__(parent)
        self.queue_manager = queue_manager
        self.config_manager = config_manager
        self.store = store or MonitorStore()
        self._extractor = extractor
        self._now = now_fn or utc_now
        self._runner = runner or self._run_in_thread
        self._busy_id: str | None = None
        self._token = 0
        self._forced: list[str] = []
        self._threads: list[QThread] = []
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.check_due)
        self._watchdog = QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.timeout.connect(self._on_timeout)
        self.store.load()

    # ---------- state ----------

    @property
    def monitors(self) -> list[Monitor]:
        return self.store.monitors

    @property
    def busy_id(self) -> str | None:
        """The id of the monitor that is being checked, or None."""
        return self._busy_id

    @property
    def interval_minutes(self) -> int:
        return self.config_manager.get_config().monitor_interval_minutes

    def next_check(self, monitor: Monitor) -> datetime | None:
        """When the monitor is checked next, or None if it is disabled."""
        if not monitor.enabled:
            return None
        return next_check_time(monitor, self.interval_minutes, self._now())

    def last_check(self, monitor: Monitor) -> datetime | None:
        return parse_time(monitor.last_check)

    def running_threads(self) -> list[QThread]:
        """Check threads that still run (they cannot be cancelled)."""
        self._threads = [thread for thread in self._threads if thread.isRunning()]
        return list(self._threads)

    # ---------- timer ----------

    def start(self) -> None:
        """Start looking at the clock."""
        self._timer.start(self.TICK_MS)

    def stop(self) -> None:
        """Stop the timer and forget the running check (app shutdown)."""
        self._timer.stop()
        self._watchdog.stop()
        self._token += 1
        self._busy_id = None
        self._forced.clear()

    # ---------- changes by the user ----------

    def add_monitor(self, url: str, preset: str = "", first_last_n: int = 0) -> Monitor | None:
        """Add a monitor and check it soon (the first check only notes the videos)."""
        monitor = self.store.add(url, preset=preset, first_last_n=first_last_n)
        if monitor is None:
            return None
        self.monitors_changed.emit()
        self.check_now(monitor.id)
        return monitor

    def remove_monitor(self, monitor_id: str) -> bool:
        if self._busy_id == monitor_id:
            # Drop the running result: the monitor is gone.
            self._token += 1
            self._watchdog.stop()
            self._busy_id = None
        self._forced = [item for item in self._forced if item != monitor_id]
        removed = self.store.remove(monitor_id)
        if removed:
            self.monitors_changed.emit()
            self._start_next()
        return removed

    def set_enabled(self, monitor_id: str, enabled: bool) -> None:
        monitor = self.store.find(monitor_id)
        if monitor is None or monitor.enabled == enabled:
            return
        monitor.enabled = enabled
        self.store.save()
        self.monitors_changed.emit()

    def set_preset(self, monitor_id: str, preset: str) -> None:
        monitor = self.store.find(monitor_id)
        if monitor is None or monitor.preset == preset:
            return
        monitor.preset = preset
        self.store.save()
        self.monitors_changed.emit()

    def check_now(self, monitor_id: str) -> bool:
        """Check this monitor as soon as no other check runs. Also if it is disabled."""
        if self.store.find(monitor_id) is None:
            return False
        if self._busy_id == monitor_id or monitor_id in self._forced:
            return True
        self._forced.append(monitor_id)
        self._start_next()
        return True

    # ---------- checks ----------

    def check_due(self) -> None:
        """One tick: start the check of a due monitor, if no check runs."""
        self._start_next()

    def _pick_next(self) -> Monitor | None:
        while self._forced:
            monitor = self.store.find(self._forced.pop(0))
            if monitor is not None:
                return monitor
        now = self._now()
        interval = self.interval_minutes
        due = [m for m in self.monitors if is_due(m, interval, now)]
        # The one that waited longest goes first.
        due.sort(key=lambda m: parse_time(m.last_check) or datetime.min.replace(tzinfo=now.tzinfo))
        return due[0] if due else None

    def _start_next(self) -> None:
        if self._busy_id is not None:
            return
        monitor = self._pick_next()
        if monitor is None:
            return
        self._busy_id = monitor.id
        self._token += 1
        token = self._token
        url = monitor.url
        extractor = self._extractor
        logger.info("Checking a monitored channel or playlist")
        self.check_started.emit(monitor.id)
        self.monitors_changed.emit()
        self._watchdog.start(self.CHECK_TIMEOUT_MS)
        self._runner(
            lambda: fetch_entries(url, extractor),
            lambda result, error: self._on_done(token, monitor.id, result, error),
        )

    def _on_timeout(self) -> None:
        monitor_id = self._busy_id
        if monitor_id is None:
            return
        # The thread may still run. Its late result has an old token and is dropped.
        self._token += 1
        self._finish_failure(monitor_id, tr("monitor_error_timeout"))

    def _on_done(self, token: int, monitor_id: str, result: Any, error: str | None) -> None:
        if token != self._token or self._busy_id != monitor_id:
            return  # late result of a check that timed out or was removed
        self._watchdog.stop()
        monitor = self.store.find(monitor_id)
        if monitor is None:
            self._busy_id = None
            self._start_next()
            return
        if error is not None or result is None:
            self._finish_failure(monitor_id, error or tr("monitor_error_no_result"))
            return
        title, entries = result
        try:
            queued = self._apply_success(monitor, title, entries)
        except Exception:
            logger.exception("Could not apply the result of a monitor check")
            self._finish_failure(monitor_id, tr("monitor_error_internal"))
            return
        self._busy_id = None
        self.monitors_changed.emit()
        self.check_finished.emit(monitor_id, queued)
        self._start_next()

    def _finish_failure(self, monitor_id: str, text: str) -> None:
        self._watchdog.stop()
        self._busy_id = None
        monitor = self.store.find(monitor_id)
        if monitor is not None:
            record_failure(monitor, text, self._now())
            self.store.save()
            label = monitor.name or monitor.url
            logger.warning(f"Monitor check failed for {label}: {text}")
            self.message.emit(tr("monitor_log_failed", name=label, error=monitor.last_error), True)
        self.monitors_changed.emit()
        self.check_finished.emit(monitor_id, 0)
        self._start_next()

    def _apply_success(self, monitor: Monitor, title: str, entries: list[FeedEntry]) -> int:
        if not monitor.name and title:
            monitor.name = title[:120]
        label = monitor.name or monitor.url
        preset = self._resolve_preset(monitor, label)
        outcome: CheckResult = apply_entries(monitor, entries, self._now())
        # Save first: a crash while queueing then skips a video instead of
        # downloading it twice at the next start.
        self.store.save()
        config = self.config_manager.get_config()
        queued = 0
        for entry in outcome.new_entries:
            try:
                task = task_for_entry(entry, preset, config.default_quality, config.output_directory)
                self.queue_manager.add_task(task)
                queued += 1
            except Exception:
                logger.exception("Could not queue a video of a monitor")
        if outcome.seeded_now:
            self.message.emit(
                tr_count("monitor_log_first_check", len(entries), name=label, queued=queued),
                False,
            )
        elif queued:
            self.message.emit(tr_count("monitor_log_queued", queued, name=label), False)
        if outcome.deferred:
            self.message.emit(tr_count("monitor_log_deferred", outcome.deferred, name=label), False)
        return queued

    def _resolve_preset(self, monitor: Monitor, label: str) -> DownloadPreset | None:
        """The preset of the monitor. A deleted one falls back to the defaults, once, with a log line."""
        if not monitor.preset:
            return None
        for preset in load_presets(self.config_manager.get_config()):
            if preset.name == monitor.preset:
                return preset
        logger.warning("The preset of a monitor was deleted, using the defaults")
        self.message.emit(tr("monitor_log_preset_missing", preset=monitor.preset, name=label), True)
        monitor.preset = ""
        return None

    # ---------- threads ----------

    def _run_in_thread(self, function: Callable[[], Any], done: Done) -> None:
        thread = _CheckThread(function, self)
        thread.done = done
        # A bound method of this QObject: the result arrives on the GUI thread.
        thread.finished_with.connect(self._on_thread_result)
        thread.finished.connect(lambda t=thread: self._forget_thread(t))
        self._threads.append(thread)
        thread.start()

    @Slot(object, object)
    def _on_thread_result(self, result: Any, error: Any) -> None:
        thread = self.sender()
        done = getattr(thread, "done", None)
        if done is not None:
            done(result, error)

    def _forget_thread(self, thread: QThread) -> None:
        if thread in self._threads:
            self._threads.remove(thread)
