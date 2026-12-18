"""
Scheduled start of the download queue ("Start at...").

The user picks a time of day. The scheduler pauses the queue, so new
downloads wait. At that time it resumes the queue, as if the user pressed
Start. Downloads that already run keep running. A task added with the
Download button ("start now") still starts at once, also while waiting for
a free slot: that is an explicit user action.

Rules:

- The time is today, or tomorrow if it already passed today.
- The schedule lives in memory only. If the app quits before the time,
  the schedule is gone. The queue file saves the queue as paused, so after
  the next start the queue stays paused until the user presses Start.
- A timer checks the wall clock at least every ``CHECK_INTERVAL_MS``. One
  long single-shot timer would miss the time after a sleep or a clock
  change. After a sleep past the time, the queue starts at the first check
  after the wake-up.
- If the queue is resumed in another way (Start button), the schedule is
  cancelled: the queue already runs.
- A modal question (quit, Stop all) runs a nested event loop. Callers
  suspend() the scheduler before it and resume() it after a No, so the
  queue does not start while the user decides.

All methods run on the GUI thread.
"""

from collections.abc import Callable
from datetime import datetime, time, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

from ..utils.logger import get_logger

logger = get_logger()


class QueueScheduler(QObject):
    """
    Starts a paused queue at a set time of day.

    Signals:
        schedule_set(datetime): a start was scheduled for this time
        schedule_cancelled(): the schedule was cancelled (by the user, or
            because the queue was started in another way)
        schedule_started(): the set time came and the queue started
        schedule_changed(): any of the above, and every check of the clock
            (for display text such as "tomorrow" that can change)
    """

    schedule_set = Signal(object)
    schedule_cancelled = Signal()
    schedule_started = Signal()
    schedule_changed = Signal()

    # Longest time between two checks of the wall clock, in milliseconds
    CHECK_INTERVAL_MS = 30_000

    def __init__(self, queue_manager, now_fn: Callable[[], datetime] | None = None, parent=None):
        """
        Args:
            queue_manager: QueueManager to pause and resume
            now_fn: Returns the current local time (tests inject a fake clock)
            parent: Qt parent
        """
        super().__init__(parent)
        self.queue_manager = queue_manager
        self._now = now_fn or datetime.now
        self._scheduled_for: datetime | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.check_now)
        paused_changed = getattr(queue_manager, "paused_changed", None)
        if paused_changed is not None:
            paused_changed.connect(self._on_paused_changed)

    @property
    def scheduled_for(self) -> datetime | None:
        """The local time of the scheduled start, or None."""
        return self._scheduled_for

    @property
    def is_scheduled(self) -> bool:
        return self._scheduled_for is not None

    def is_tomorrow(self) -> bool:
        """True if the scheduled start is on a later day than today."""
        return self._scheduled_for is not None and self._scheduled_for.date() > self._now().date()

    @staticmethod
    def next_occurrence(at: time, now: datetime) -> datetime:
        """
        The next time the clock shows ``at``: today, or tomorrow if it passed.

        A time equal to the current minute counts as passed, so the queue
        never starts at once by surprise.
        """
        target = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return target

    def schedule_at(self, at: time) -> datetime:
        """
        Pause the queue and start it at ``at`` (today or tomorrow).

        A new time replaces an older schedule.

        Returns:
            The local date and time of the start
        """
        target = self.next_occurrence(at, self._now())
        self._scheduled_for = target
        if not self.queue_manager.is_paused:
            # Keep the Download button's "start now" tasks: they wait for a
            # slot, not for the set time.
            self.queue_manager.pause_queue(keep_start_now=True)
        logger.info(f"Queue start scheduled for {target:%Y-%m-%d %H:%M}")
        self._arm_timer()
        self.schedule_set.emit(target)
        self.schedule_changed.emit()
        return target

    def cancel(self) -> bool:
        """
        Cancel the schedule. The queue stays paused.

        Returns:
            True if a schedule was cancelled
        """
        if self._scheduled_for is None:
            return False
        self._clear()
        logger.info("Scheduled queue start cancelled")
        self.schedule_cancelled.emit()
        self.schedule_changed.emit()
        return True

    def stop(self) -> None:
        """Forget the schedule without signals (app shutdown)."""
        self._clear()

    def suspend(self) -> None:
        """Stop checking the clock for now (keeps the schedule). Undo with resume()."""
        self._timer.stop()

    def resume(self) -> None:
        """Check the clock again after suspend(). Starts the queue if the time passed meanwhile."""
        self.check_now()

    def check_now(self) -> None:
        """Start the queue if the set time has come, else check again later."""
        if self._scheduled_for is None:
            return
        if self._now() >= self._scheduled_for:
            self._fire()
            return
        self._arm_timer()
        self.schedule_changed.emit()

    def _arm_timer(self) -> None:
        """Check again when the time comes, but at most CHECK_INTERVAL_MS from now."""
        if self._scheduled_for is None:
            return
        remaining_ms = int((self._scheduled_for - self._now()).total_seconds() * 1000)
        # +50 ms, so the check does not land a moment before the time.
        self._timer.start(max(0, min(self.CHECK_INTERVAL_MS, remaining_ms + 50)))

    def _fire(self) -> None:
        # Clear first: resume_queue emits paused_changed(False), which must
        # not count as "started in another way".
        self._clear()
        logger.info("Scheduled time reached, starting the queue")
        self.queue_manager.resume_queue()
        self.queue_manager.start_queue()
        self.schedule_started.emit()
        self.schedule_changed.emit()

    def _clear(self) -> None:
        self._scheduled_for = None
        self._timer.stop()

    def _on_paused_changed(self, paused: bool) -> None:
        """The queue was resumed in another way: the schedule is no longer needed."""
        if not paused and self._scheduled_for is not None:
            logger.info("Queue started before the scheduled time")
            self.cancel()
