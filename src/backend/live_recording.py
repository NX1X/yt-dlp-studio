"""
Live stream recording for YT-DLP Studio (1.4.0).

This module holds the parts of a live recording that yt-dlp does not do
for a GUI app. It never imports yt_dlp (``yt_dlp_wrapper`` does, and passes in
what is needed), so it can be tested with plain objects.

How the pieces fit:

- Waiting. yt-dlp's ``wait_for_video`` sleeps in a loop that nothing can
  interrupt, so Cancel would hang. ``wait_plan`` works out how long to wait
  (the same rule as yt-dlp), and the wrapper replaces yt-dlp's wait with a
  loop that waits on ``LiveSession.stop_event``.
- Stopping. A normal cancel makes yt-dlp raise at the next progress report
  and leaves a ``.part`` file. A live recording must end cleanly instead:
  yt-dlp then finishes the file as if the stream had ended (it does the same
  for Ctrl+C on a live stream). For an FFmpeg download, ``LiveSession`` writes
  ``q`` to FFmpeg's stdin, so FFmpeg closes the file properly. For a download
  that reports progress (fragments, for "record from the start"), the
  wrapper's progress hook raises ``KeyboardInterrupt``, and yt-dlp ends the
  download without an error.
- Last resort. If yt-dlp still ends with a ``.part`` file and an error,
  ``finalize_part_file`` renames the file, so the recording is kept.
- Maximum length. ``LiveSession`` stops the recording by itself when the
  length is reached.
- Progress. An FFmpeg download sends no progress reports, so ``LiveSession``
  reports the elapsed time and the size of the ``.part`` file every second.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from typing import Any

from ..utils.logger import get_logger
from ..utils.translations import tr

logger = get_logger()

# Seconds between two progress reports and between the checks of the length.
MONITOR_INTERVAL = 1.0

# yt-dlp runs the download in the thread that called the wrapper, and so does
# FFmpegFD. This maps that thread to the live session, so the process tracker
# can find the session of the thread that started FFmpeg.
_sessions: dict[int, LiveSession] = {}
_sessions_lock = threading.Lock()


def wait_plan(ie_result: dict[str, Any], wait_range: tuple[int, int], now: float) -> tuple[float, float | None]:
    """How long to wait for a stream that has not started.

    The rule is the one of yt-dlp's ``wait_for_video``: wait until the
    planned start, but not less than the first and not more than the second
    number of ``wait_range``. With no planned start, wait the first number.

    Args:
        ie_result: The info yt-dlp has so far (``release_timestamp`` is read).
        wait_range: (shortest, longest) wait in seconds.
        now: The current time as a Unix time.

    Returns:
        (seconds to wait, planned start as a Unix time or None)
    """
    shortest, longest = wait_range
    release = ie_result.get("release_timestamp") if isinstance(ie_result, dict) else None
    scheduled = float(release) if isinstance(release, (int, float)) and not isinstance(release, bool) else None
    diff = (scheduled - now) if scheduled is not None else 0
    seconds = min(max(diff, shortest or 0), longest or float("inf"))
    return seconds, scheduled


def finalize_part_file(part_path: str, extension: str = "") -> str | None:
    """Rename a ``.part`` file of a stopped recording to its final name.

    A name that is taken gets " (1)", " (2)" and so on, so nothing is ever
    overwritten.

    Args:
        part_path: The ``.part`` file.
        extension: A new extension (for example ".ts") for a file whose
            content does not match the planned one, or "" to keep it.

    Returns:
        The final path, or None if there is no usable ``.part`` file
        (missing, empty or a name without the ``.part`` ending).
    """
    if not part_path or not part_path.endswith(".part"):
        return None
    try:
        if not os.path.isfile(part_path) or os.path.getsize(part_path) <= 0:
            return None
        base = part_path[: -len(".part")]
        if extension:
            base = os.path.splitext(base)[0] + extension
        target = base
        stem, ext = os.path.splitext(base)
        number = 0
        while os.path.exists(target):
            number += 1
            target = f"{stem} ({number}){ext}"
        os.rename(part_path, target)
        return target
    except OSError:
        logger.exception("Could not keep the partial recording")
        return None


def _quit_process(process: Any) -> None:
    """Ask FFmpeg to finish the file and exit.

    ``q`` on stdin is FFmpeg's own "stop and close the output" command; it
    works on every platform. If stdin is gone, end the process.
    """
    try:
        process.stdin.write(b"q")
        process.stdin.flush()
    except (OSError, ValueError, AttributeError):
        try:
            process.terminate()
        except OSError:
            logger.debug("Could not stop FFmpeg", exc_info=True)


class LiveSession:
    """State of one live recording: waiting, recording, stopping.

    Thread safety: ``request_stop`` is called from the GUI thread, the rest
    from the download thread and the monitor thread. The flags are plain
    booleans or events, and the process is guarded by a lock.
    """

    def __init__(
        self,
        *,
        max_seconds: int = 0,
        emit: Callable[[dict[str, Any]], None] | None = None,
        log: Callable[[str], None] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        interval: float = MONITOR_INTERVAL,
    ) -> None:
        """
        Args:
            max_seconds: Stop by itself after this many seconds. 0 is no limit.
            emit: Gets the progress dicts (same shape as yt-dlp's hooks).
            log: Gets a short message for the user's Activity log.
            monotonic: The clock. Tests replace it.
            interval: Seconds between two monitor checks.
        """
        self.max_seconds = max(0, int(max_seconds or 0))
        self._emit = emit
        self._log = log
        self._monotonic = monotonic
        self._interval = interval
        self.stop_event = threading.Event()
        self.recording = False
        self.limit_reached = False
        self.final_path = ""  # the name the file gets when it is finished
        self.part_path = ""  # the file that grows while recording
        self.mpegts = False  # FFmpeg writes MPEG-TS (a live HLS stream) into the .part file
        self._process: Any = None
        self._lock = threading.Lock()
        self._started_at = 0.0
        self._monitor: threading.Thread | None = None
        self._closed = threading.Event()

    # -- stop -----------------------------------------------------------

    @property
    def stop_requested(self) -> bool:
        """True after ``request_stop``."""
        return self.stop_event.is_set()

    def request_stop(self) -> None:
        """End the recording cleanly and keep the file (or end the wait)."""
        self.stop_event.set()
        with self._lock:
            process = self._process
        if process is not None:
            _quit_process(process)

    # -- recording ------------------------------------------------------

    def note_process(self, process: Any) -> None:
        """Called when FFmpeg starts. The last argument is the ``.part`` file."""
        args = getattr(process, "args", None)
        last = args[-1] if isinstance(args, (list, tuple)) and args else ""
        with self._lock:
            self._process = process
        self.mpegts = isinstance(args, (list, tuple)) and "mpegts" in args
        if isinstance(last, str) and last.endswith(".part"):
            # yt-dlp gives FFmpeg the name with a "file:" prefix.
            last = last.removeprefix("file:")
            self.part_path = last
            self.final_path = last[: -len(".part")]
        self.begin_recording()
        if self.stop_requested:  # Cancel came while FFmpeg was starting
            _quit_process(process)

    def note_hook(self, data: dict[str, Any]) -> None:
        """Called for each progress report of yt-dlp. Keeps the file names."""
        tmp = data.get("tmpfilename")
        final = data.get("filename")
        if isinstance(tmp, str) and tmp:
            self.part_path = tmp
        if isinstance(final, str) and final:
            self.final_path = final
        self.begin_recording()

    def begin_recording(self) -> None:
        """Start the clock, the length limit and the progress reports (once)."""
        with self._lock:
            if self.recording:
                return
            self.recording = True
            self._started_at = self._monotonic()
        self._monitor = threading.Thread(target=self._monitor_loop, name="live-recording-monitor", daemon=True)
        self._monitor.start()

    def elapsed(self) -> int:
        """Seconds since the recording began."""
        if not self.recording:
            return 0
        return max(0, int(self._monotonic() - self._started_at))

    def part_size(self) -> int:
        """Size of the growing file in bytes, 0 if there is none yet."""
        try:
            return os.path.getsize(self.part_path) if self.part_path else 0
        except OSError:
            return 0

    def close(self) -> None:
        """Stop the monitor thread. Call when the download call has ended."""
        self._closed.set()
        monitor = self._monitor
        if monitor is not None and monitor is not threading.current_thread():
            monitor.join(timeout=2)

    def _monitor_loop(self) -> None:
        while not self._closed.wait(self._interval):
            self.check_once()

    def check_once(self) -> None:
        """One monitor step: stop at the maximum length, report the progress."""
        elapsed = self.elapsed()
        if self.max_seconds and elapsed >= self.max_seconds and not self.stop_requested:
            self.limit_reached = True
            if self._log:
                self._log(tr("live_log_limit_reached"))
            self.request_stop()
        if self._emit is not None and self._process is not None:
            # An FFmpeg download sends no progress of its own.
            try:
                self._emit(
                    {
                        "status": "downloading",
                        "live": True,
                        "downloaded_bytes": self.part_size(),
                        "elapsed": elapsed,
                        "filename": self.final_path,
                    }
                )
            except Exception:
                logger.exception("Error in live progress callback")

    # -- waiting --------------------------------------------------------

    def report_waiting(self, scheduled: float | None, remaining: float) -> None:
        """Tell the UI that the stream has not started."""
        if self._emit is None:
            return
        try:
            self._emit({"status": "waiting", "live": True, "scheduled_start": scheduled, "remaining": remaining})
        except Exception:
            logger.exception("Error in live progress callback")


def bind_session(session: LiveSession | None) -> None:
    """Make ``session`` the live session of the calling thread (None removes it)."""
    ident = threading.get_ident()
    with _sessions_lock:
        if session is None:
            _sessions.pop(ident, None)
        else:
            _sessions[ident] = session


def _is_ffmpeg(command: Any) -> bool:
    first = command[0] if isinstance(command, (list, tuple)) and command else command
    return isinstance(first, str) and os.path.basename(first).lower().startswith("ffmpeg")


def install_process_tracker(external_module: Any) -> None:
    """Make yt-dlp's external downloader tell the live session about FFmpeg.

    ``external_module`` is ``yt_dlp.downloader.external``. Its ``Popen`` is
    replaced by a subclass that reports each FFmpeg process to the session of
    the calling thread. Threads without a session are not affected. Calling
    this twice does nothing.
    """
    base = external_module.Popen
    if getattr(base, "_studio_tracking", False):
        return

    class TrackingPopen(base):  # type: ignore[misc, valid-type]
        _studio_tracking = True

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            with _sessions_lock:
                session = _sessions.get(threading.get_ident())
            command = args[0] if args else kwargs.get("args")
            if session is not None and _is_ffmpeg(command):
                session.note_process(self)

    external_module.Popen = TrackingPopen
