"""
Download worker with threading for YT-DLP Studio.

This module provides a threaded worker for non-blocking downloads.
Uses Qt's QThread for safe GUI updates via signals.
"""

import os
import re
import time
from typing import Any

from PySide6.QtCore import QThread, Signal

from ..models.download_task import DownloadTask
from ..utils.constants import PROGRESS_UPDATE_INTERVAL
from ..utils.logger import get_logger
from ..utils.translations import tr
from .download_options import DownloadOptions, supports_live_from_start, valid_live_max_minutes, valid_max_fps
from .download_preferences import DownloadPreferences, get_download_preferences
from .format_handler import FormatHandler
from .progress_handler import ProgressHandler
from .yt_dlp_wrapper import YtDlpWrapper

logger = get_logger()


def download_options_for(task: DownloadTask, preferences: DownloadPreferences | None = None) -> DownloadOptions:
    """Turn the settings stored on a queue task into download options.

    Args:
        task: The queue task (URL, quality and the Download tab choices).
        preferences: The advanced settings (cookies, proxy, file name,
            automatic folders, codecs, custom format). None uses the current ones.
    """
    prefs = preferences or get_download_preferences()
    # Use the task flag (set by the UI). Do NOT re-derive audio mode from
    # the quality name: "Best Quality" in audio mode has no "kbps".
    audio_only = task.audio_only
    return DownloadOptions(
        task.url,
        task.output_directory,
        FormatHandler.get_format_string(task.quality),
        audio_only=audio_only,
        audio_quality=FormatHandler.get_audio_quality(task.quality) if audio_only else "192",
        audio_format=task.audio_format,
        video_container=task.video_container,
        download_thumbnail=task.download_thumbnail,
        embed_thumbnail=getattr(task, "embed_thumbnail", False),
        download_subtitles=task.download_subtitles,
        subtitle_mode=getattr(task, "subtitle_mode", "embed"),
        subtitle_languages=task.subtitle_languages,
        selected_subtitles=getattr(task, "selected_subtitles", None),
        download_metadata=getattr(task, "download_metadata", False),
        download_comments=getattr(task, "download_comments", False),
        speed_limit=task.speed_limit,
        auto_number_duplicates=getattr(task, "auto_number_duplicates", True),
        cookies_browser=prefs.cookies_browser,
        cookies_profile=prefs.cookies_profile,
        proxy=prefs.proxy,
        filename_preset=prefs.filename_preset,
        custom_filename_template=prefs.custom_filename_template,
        video_codec=prefs.video_codec,
        audio_codec=prefs.audio_codec,
        custom_format=prefs.custom_format,
        auto_folder=prefs.auto_folder,
        max_fps=0 if audio_only else valid_max_fps(getattr(task, "max_fps", 0)),
        live_stream=getattr(task, "live_mode", False),
        live_from_start=getattr(task, "live_from_start", False) and supports_live_from_start(task.url),
        live_max_seconds=valid_live_max_minutes(getattr(task, "live_max_minutes", 0)) * 60,
    )


def relative_output_name(path: str, output_directory: str) -> str:
    """The path of a downloaded file, relative to the download folder.

    With automatic folders the file is in a subfolder, for example
    ``Channel/Title.mp4``. A file outside the folder (or on another drive)
    gives its name only, as before 1.2.0. The folder is expanded the same way
    as in ``DownloadTask.output_path``.
    """
    folder = os.path.abspath(os.path.expandvars(os.path.expanduser(output_directory or "")))
    try:
        relative = os.path.relpath(os.path.abspath(path), folder)
    except ValueError:  # another drive on Windows
        return os.path.basename(path)
    if os.path.isabs(relative) or relative == os.curdir or relative.split(os.sep)[0] == os.pardir:
        return os.path.basename(path)
    return relative


_YTDLP_PREFIX = re.compile(r"^\[[^\]]+\]\s*[^:\s]+:\s*")


def short_ytdlp_reason(error: str | None) -> str | None:
    """
    The readable part of a yt-dlp error, or None.

    "yt-dlp finished without writing a file: ERROR: [youtube] abc: The
    uploader has not made this video available in your country" gives "The
    uploader has not made this video available in your country".
    """
    if not error or "ERROR:" not in error:
        return None  # no reason from yt-dlp: keep the plain "Download failed"
    text = error.rsplit("ERROR:", 1)[-1].strip()
    text = _YTDLP_PREFIX.sub("", text).strip()
    return text or None


class DownloadWorker(QThread):
    """
    Worker thread for handling downloads without blocking the GUI.

    Uses Qt signals to communicate progress back to the main GUI thread.
    This ensures the UI remains responsive during downloads.

    Signals:
        progress_updated: Emitted when download progress changes
            Args: (dict) Cleaned progress data from ProgressHandler
        download_started: Emitted when download begins
            Args: (str) Video title
        download_completed: Emitted when download finishes successfully
            Args: (str) Output filename
        download_failed: Emitted when download fails
            Args: (str) Error message
        log_message: Emitted for log messages
            Args: (str) Log message text

    Example:
        >>> worker = DownloadWorker(task)
        >>> worker.progress_updated.connect(update_progress_bar)
        >>> worker.download_completed.connect(on_complete)
        >>> worker.download_failed.connect(on_error)
        >>> worker.start()  # Runs in background
    """

    # Define signals for communication with GUI
    progress_updated = Signal(dict)  # Progress data
    download_started = Signal(str)  # Video title
    download_completed = Signal(str)  # Filename
    download_failed = Signal(str)  # Error message
    log_message = Signal(str)  # Log messages

    def __init__(self, task: DownloadTask):
        """
        Initialize download worker.

        Args:
            task: DownloadTask to process
        """
        super().__init__()
        self.task = task
        self.wrapper: YtDlpWrapper | None = None
        self._is_cancelled = False
        self._last_progress_time = 0.0  # For throttling progress updates
        logger.debug(f"DownloadWorker created for: {task.url}")

    def run(self) -> None:
        """
        Run the download in background thread.

        This method is called automatically when worker.start() is invoked.
        It should NOT be called directly.
        """
        logger.info(f"Download worker started for: {self.task.url}")

        try:
            # Mark task as started
            self.task.start()

            # One snapshot of the advanced settings for the info look-up and
            # the download, so a save in Settings meanwhile cannot mix them.
            preferences = get_download_preferences()

            # Create wrapper with progress callback
            self.wrapper = YtDlpWrapper(
                progress_callback=self._on_progress,
                preferences=preferences,
                log_callback=self.log_message.emit,
            )

            # Emit log message
            self.log_message.emit(f"Starting download: {self.task.url}")

            # Get video info first (optional, for better UX)
            try:
                video_info = self.wrapper.get_video_info(self.task.url)
                if video_info:
                    # Plain attribute: the Queue tab shows it while the file
                    # name is not known yet.
                    if video_info.title:
                        self.task.title = video_info.title
                    if video_info.is_live_stream and not self.task.live_mode:
                        # A live stream is always recorded as one: it waits for
                        # the start, and Stop keeps the file.
                        self.task.live_mode = True
                        self.log_message.emit(tr("live_log_detected"))
                    self.download_started.emit(video_info.title)
                    self.log_message.emit(f"Downloading: {video_info.title}")
                else:
                    self.download_started.emit(tr("download_title_fallback"))
                    self.log_message.emit("Starting download...")
            except Exception as e:
                logger.warning(f"Could not extract video info: {e}")
                self.download_started.emit(tr("download_title_fallback"))

            options = download_options_for(self.task, preferences)

            # Check if cancelled before downloading
            if self._is_cancelled:
                self._handle_cancellation()
                return

            success = self.wrapper.download(options)

            # Check result. Stop on a live recording keeps the file: that is a success.
            if success and self.wrapper.recording_kept:
                self._handle_success()
            elif self._is_cancelled:
                self._handle_cancellation()
            elif success:
                self._handle_success()
            else:
                # A clear reason for cookie, sign-in and proxy failures.
                # Otherwise yt-dlp's own reason, shortened (for example "The
                # uploader has not made this video available in your country").
                reason = self.wrapper.user_error or short_ytdlp_reason(self.wrapper.last_error)
                self._handle_failure(reason or "Download failed")

        except Exception as e:
            error_msg = tr("errdownload_unexpected", error=str(e))
            logger.exception("Download worker error")
            self._handle_failure(error_msg)

    def cancel(self) -> None:
        """
        Request download cancellation.

        Note: Cancellation may not be immediate due to yt-dlp limitations.
        """
        logger.info("Download cancellation requested")
        self._is_cancelled = True

        if self.wrapper:
            self.wrapper.cancel_download()

        self.log_message.emit("Cancelling download...")

    def _on_progress(self, raw_data: dict[str, Any]) -> None:
        """
        Handle progress updates from yt-dlp.

        Throttled to PROGRESS_UPDATE_INTERVAL to avoid excessive UI updates.

        Args:
            raw_data: Raw progress data from yt-dlp
        """
        # Check if cancelled
        if self._is_cancelled:
            return

        # Throttle progress updates to avoid UI lag
        current_time = time.time()
        status = raw_data.get("status", "")
        if status == "waiting":
            self._on_waiting(raw_data)
            return
        if status == "downloading" and (current_time - self._last_progress_time) < PROGRESS_UPDATE_INTERVAL:
            return  # Skip this update
        self._last_progress_time = current_time

        # Parse progress data
        clean_data = ProgressHandler.parse_progress(raw_data)

        # Update task
        if clean_data["live"]:
            # No percent and no ETA for a live stream: the size and the time so far.
            self.task.clear_live_state()
            self.task.live_recording = True
            self.task.live_elapsed = clean_data["elapsed"]
        self.task.update_progress(
            progress_percent=clean_data["percent"],
            download_speed=clean_data["speed"],
            eta_seconds=clean_data["eta"],
            downloaded_bytes=clean_data["downloaded"],
            file_size=clean_data["downloaded"] if clean_data["live"] else clean_data["total"],
        )

        # Emit signal to GUI
        self.progress_updated.emit(clean_data)

        # Create and emit log message
        if clean_data["status"] == "downloading":
            log_msg = ProgressHandler.create_progress_message(clean_data)
            self.log_message.emit(log_msg)

    def _on_waiting(self, raw_data: dict[str, Any]) -> None:
        """The stream has not started: show it in the UI (the log gets one line)."""
        clean_data = ProgressHandler.parse_progress(raw_data)
        first = not self.task.live_waiting
        self.task.live_waiting = True
        self.task.live_scheduled_start = clean_data["scheduled_start"]
        self.task.live_recording = False
        if first:
            self.log_message.emit(tr("live_waiting_status"))
        self.progress_updated.emit(clean_data)

    def _handle_success(self) -> None:
        """Handle successful download completion (v3.0.0 - added success alert)."""
        logger.info("Download completed successfully")
        output_files = self.wrapper.last_output_files if self.wrapper else []
        title = self.wrapper.last_title if self.wrapper else None
        if title:
            self.task.title = title
        if output_files:
            # Store the path relative to task.output_directory (with the
            # automatic subfolder, if any). output_path(), the history and
            # "Open file" join it to the folder again.
            filename = relative_output_name(output_files[0], self.task.output_directory)
        else:
            filename = self.task.filename or ("audio file" if self.task.audio_only else "video file")
        self.task.complete(filename)
        # The log and the notification show the file name only.
        shown_name = os.path.basename(filename)
        self.log_message.emit(f"Download completed: {shown_name}")

        # Play system success sound (v3.0.0, cross-platform v3.2.0)
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_OK)
        except ImportError:
            try:
                from PySide6.QtWidgets import QApplication

                app = QApplication.instance()
                if app:
                    app.beep()
            except Exception as beep_error:
                logger.debug(f"Completion beep failed (non-fatal): {beep_error}")

        self.download_completed.emit(shown_name)

    def _handle_failure(self, error_message: str) -> None:
        """
        Handle download failure (v3.0.0 - added error alert).

        Args:
            error_message: Error description
        """
        logger.error(f"Download failed: {error_message}")
        self.task.fail(error_message)
        self.log_message.emit(f"Download failed: {error_message}")

        # Play system error sound (v3.0.0, cross-platform v3.2.0)
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_ICONHAND)
        except ImportError:
            try:
                from PySide6.QtWidgets import QApplication

                app = QApplication.instance()
                if app:
                    app.beep()
            except Exception as beep_error:
                logger.debug(f"Failure beep failed (non-fatal): {beep_error}")

        self.download_failed.emit(error_message)

    def _handle_cancellation(self) -> None:
        """Handle download cancellation."""
        logger.info("Download cancelled")
        self.task.cancel()
        self.log_message.emit("Download cancelled by user")
        self.download_failed.emit("Download cancelled")

    def is_running(self) -> bool:
        """
        Check if worker is currently running.

        Returns:
            True if running, False otherwise
        """
        return self.isRunning()
