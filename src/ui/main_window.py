"""
Main window for YT-DLP Studio.

The main application window with tabs for Download and Settings.
"""

import sys
from datetime import UTC
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QSize, Qt, QTimer, QTranslator
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QMessageBox, QStatusBar, QTabWidget

from ..backend.channel_monitor_manager import ChannelMonitorManager
from ..backend.config_manager import ConfigManager
from ..backend.history_manager import HistoryManager
from ..backend.queue_manager import QueueManager
from ..utils.constants import APP_DATA_DIR, APP_NAME, WINDOW_MIN_HEIGHT, WINDOW_MIN_WIDTH
from ..utils.logger import get_logger
from ..utils.process_exit import note_threads_left_running
from ..utils.translations import get_translation_manager, tr, tr_count
from .about_tab import AboutTab
from .display_format import ltr
from .download_tab import DownloadTab
from .help_links import anchor_for_tab, open_guide
from .history_tab import HistoryTab
from .monitor_dialog import MonitorDialog
from .queue_tab import QueueTab
from .settings_tab import SettingsTab
from .status_messages import show_status
from .theme import ThemeMode, get_theme_manager

logger = get_logger()


class MainWindow(QMainWindow):
    """
    Main application window.

    Contains tabbed interface with:
    - Download tab
    - Settings tab

    Also provides menu bar and status bar.

    Example:
        >>> window = MainWindow(config_manager)
        >>> window.show()
    """

    def __init__(self, config_manager: ConfigManager):
        """
        Initialize main window.

        Args:
            config_manager: ConfigManager instance
        """
        super().__init__()
        self.config_manager = config_manager

        # Initialize translation manager (v1.8.0)
        self.translation_manager = get_translation_manager()

        # Initialize theme manager (v1.8.0)
        self.theme_manager = get_theme_manager()

        # Create notification manager (v1.7.0)
        from ..utils.notification_manager import NotificationManager

        self.notification_manager = NotificationManager(self)
        self.notification_manager.set_enabled(self.config_manager.get_config().notifications_enabled)

        # Hide-to-tray state. _quitting is set by an explicit Quit (tray
        # menu or Ctrl+Q), so the close that follows really exits.
        self._close_to_tray = self.config_manager.get_config().close_to_tray
        self._quitting = False
        self._tray_hint_shown = False

        # Create history manager (v2.0.0) first: the queue records finished
        # downloads in it.
        self.history_manager = HistoryManager()

        # Create queue manager with notification support (v1.7.0). The queue
        # file sits next to the history file in APP_DATA_DIR.
        self.queue_manager = QueueManager(
            max_concurrent=3,
            notification_manager=self.notification_manager,
            persist_path=APP_DATA_DIR / QueueManager.QUEUE_FILE,
            history_manager=self.history_manager,
        )

        self._setup_ui()
        self._apply_theme()
        self._apply_rtl_layout()
        self._restore_window_state()
        # Larger text may need a wider window than the normal minimum.
        self.theme_manager.theme_changed.connect(self._schedule_fit_minimum_size)
        self._schedule_fit_minimum_size()
        # Restore the saved queue after the Queue tab exists, so the tab
        # shows the restored tasks. Saving starts only after this call.
        self.queue_manager.load_queue()
        self.monitor_manager.start()
        self._maybe_check_updates_on_startup()
        logger.info("MainWindow initialized")

    def _maybe_check_updates_on_startup(self) -> None:
        """
        Run a silent background update check at launch, if opted in.

        Skips entirely unless the user enabled it, and throttles to at most
        one check per 24h. Failures stay silent (logged only). A dialog is
        shown only for a genuinely new release the user has not skipped.
        """
        config = self.config_manager.get_config()
        if not config.check_updates_on_startup:
            return

        if config.last_update_check:
            try:
                from datetime import datetime

                last = datetime.fromisoformat(config.last_update_check)
                if (datetime.now(UTC) - last).total_seconds() < 24 * 3600:
                    logger.debug("Skipping startup update check (checked within 24h)")
                    return
            except ValueError:
                pass  # malformed timestamp -> just check again

        from .update_dialog import UpdateCheckThread

        logger.info("Running silent startup update check")
        self._startup_update_thread = UpdateCheckThread(self)
        self._startup_update_thread.check_complete.connect(self._on_startup_update_check)
        self._startup_update_thread.start()

    def _on_startup_update_check(self, result) -> None:
        """Surface the update dialog only for a new, non-skipped release."""
        from datetime import datetime

        if result.error:
            logger.info(f"Startup update check failed silently: {result.error}")
            return

        self.config_manager.update_config(last_update_check=datetime.now(UTC).isoformat())

        if not (result.update_available and result.release_info):
            return

        config = self.config_manager.get_config()
        new_version = result.release_info.get("version", "")
        if new_version and new_version == config.skipped_update_version:
            logger.info(f"Skipping prompt for user-skipped version {new_version}")
            return

        from .update_dialog import UpdateDialog

        logger.info(f"Startup check found update: {new_version}")
        UpdateDialog(result.release_info, self, self.config_manager).exec()

    def _setup_ui(self) -> None:
        """Set up the main window UI."""
        # Set window title
        self.setWindowTitle(APP_NAME)

        # Set minimum size
        self.setMinimumSize(QSize(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT))

        # Set application icon. Prefer the PNG (renders without the Qt SVG
        # image plugin, which a frozen Linux build may not bundle), then fall
        # back to the SVG for the crisp vector when running from source.
        import os

        icons_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "resources", "icons")
        for icon_name in ("favicon.png", "favicon.svg", "favicon.ico"):
            icon_path = os.path.join(icons_dir, icon_name)
            if os.path.exists(icon_path):
                self.setWindowIcon(QIcon(icon_path))
                break

        # Create central tab widget
        self.tabs = QTabWidget()

        # Create tabs
        self.download_tab = DownloadTab(self.config_manager, self.queue_manager)
        self.queue_tab = QueueTab(self.queue_manager)
        # "Start at...": the Queue tab owns the scheduler, the activity log
        # on the Download tab records it.
        self.queue_scheduler = self.queue_tab.scheduler
        self.download_tab.connect_scheduler(self.queue_scheduler)
        # Monitored channels and playlists (1.4.0): a timer checks them while
        # the app runs, in the window or in the tray.
        self.monitor_manager = ChannelMonitorManager(self.queue_manager, self.config_manager, parent=self)
        self.monitor_manager.message.connect(self._on_monitor_message)
        self.queue_tab.monitor_channels_requested.connect(self._open_monitor_dialog)
        self.history_tab = HistoryTab(self.history_manager, config_manager=self.config_manager)
        # New history entries show up without pressing Refresh.
        self.queue_manager.history_recorded.connect(self.history_tab.refresh)
        self.settings_tab = SettingsTab(self.config_manager)
        self.about_tab = AboutTab()

        # Connect settings to download tab (v1.9.0 smart folder logic)
        self.settings_tab.default_folder_changed.connect(self.download_tab.update_output_directory)
        self.settings_tab.notifications_enabled_changed.connect(self.notification_manager.set_enabled)
        self.settings_tab.close_to_tray_changed.connect(self.set_close_to_tray)

        # Links between the tabs
        self.download_tab.open_queue_requested.connect(lambda: self.tabs.setCurrentWidget(self.queue_tab))
        self.download_tab.open_settings_requested.connect(lambda: self.tabs.setCurrentWidget(self.settings_tab))
        # A download preset can change the file name and format options.
        self.download_tab.advanced_options_changed.connect(
            lambda: self.settings_tab.advanced_options.load_format_options(self.config_manager.get_config())
        )
        # Browse or a preset on the Download tab saves a new default folder.
        self.download_tab.output_directory_saved.connect(self.settings_tab.show_output_directory)
        self.queue_tab.go_to_download_requested.connect(lambda: self.tabs.setCurrentWidget(self.download_tab))
        self.history_tab.download_again_requested.connect(self._download_again)

        # Add tabs with translations (v2.0.0 - added History and About tabs)
        self.tabs.addTab(self.download_tab, tr("tab_download"))
        self.tabs.addTab(self.queue_tab, tr("tab_queue"))
        self.tabs.addTab(self.history_tab, tr("tab_history"))
        self.tabs.addTab(self.settings_tab, tr("tab_settings"))
        self.tabs.addTab(self.about_tab, tr("tab_about"))

        # Set as central widget
        self.setCentralWidget(self.tabs)

        # Tray icon for desktop notifications. It is created here, on the GUI
        # thread, and owned by the notification manager for the window's
        # lifetime. Without a tray, the manager falls back to notify-send.
        self.notification_manager.show_window_requested.connect(self._show_from_tray)
        self.notification_manager.quit_requested.connect(self.quit_application)
        self.notification_manager.setup_system_tray(self.windowIcon())

        # The tray tooltip shows queue progress. QueueManager emits its
        # signals on the GUI thread, so the slot may touch the tray icon.
        self.queue_manager.queue_updated.connect(self._update_tray_tooltip)
        self._update_tray_tooltip()

        # Ctrl+Q always quits, also when closing only hides to the tray.
        self.quit_shortcut = QShortcut(QKeySequence("Ctrl+Q"), self)
        self.quit_shortcut.activated.connect(self.quit_application)

        # F1 opens the guide on the website, at the section of the current tab.
        self.help_shortcut = QShortcut(QKeySequence(Qt.Key.Key_F1), self)
        self.help_shortcut.activated.connect(self.open_online_help)

        # Status bar: short confirmations on the left (status_messages.py),
        # the queue state ("Downloading 2 of 5", "Idle") on the right.
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.queue_status_label = QLabel()
        self.queue_status_label.setObjectName("queueStatusLabel")
        self.status_bar.addPermanentWidget(self.queue_status_label)
        self.queue_manager.queue_updated.connect(self._update_queue_status)
        self.queue_manager.paused_changed.connect(self._update_queue_status)
        self._update_queue_status()

        logger.debug("Main window UI setup complete")

    def _show_from_tray(self) -> None:
        """Bring the window to the front from the tray icon."""
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def set_close_to_tray(self, enabled: bool) -> None:
        """
        Turn hide-to-tray on close on or off.

        Args:
            enabled: True to hide the window on close instead of quitting
        """
        self._close_to_tray = enabled
        logger.debug(f"Close to tray {'enabled' if enabled else 'disabled'}")

    def _should_hide_to_tray(self) -> bool:
        """Return True if a close should hide the window instead of quitting."""
        return self._close_to_tray and not self._quitting and self.notification_manager.has_visible_tray_icon()

    def open_online_help(self) -> None:
        """Open the online guide at the section of the current tab."""
        open_guide(self.current_guide_anchor())

    def current_guide_anchor(self) -> str:
        """The guide anchor for the tab that is open (empty for the top of the guide)."""
        tab_keys = {
            self.download_tab: "download",
            self.queue_tab: "queue",
            self.history_tab: "history",
            self.settings_tab: "settings",
            self.about_tab: "about",
        }
        return anchor_for_tab(tab_keys.get(self.tabs.currentWidget(), ""))

    def quit_application(self) -> None:
        """
        Really quit, also in tray mode (tray menu Quit and Ctrl+Q).

        Runs the normal close path in closeEvent. If the user cancels the
        close (download in progress), the app keeps running.
        """
        self._quitting = True
        if not self.close():
            self._quitting = False

    def _show_tray_hint_once(self) -> None:
        """Tell the user once per session that the app still runs in the tray."""
        if self._tray_hint_shown:
            return
        self._tray_hint_shown = True
        self.notification_manager.show_tray_message(tr("tray_still_running"))

    def tray_tooltip_text(self) -> str:
        """
        Build the tray tooltip from the queue counts.

        Returns:
            The app name when idle, else the app name with the number of
            running and waiting downloads
        """
        stats = self.queue_manager.get_queue_statistics()
        active = stats.get("active", 0)
        pending = stats.get("pending", 0)
        if active == 0 and pending == 0:
            return APP_NAME
        return tr("tray_tooltip_busy", app=APP_NAME, active=active, pending=pending)

    def queue_status_text(self) -> str:
        """
        Queue state for the status bar.

        Returns:
            "Downloading 2 of 5" while downloads run (running of running
            plus waiting), "Queue paused, 3 waiting" for a paused queue with
            waiting downloads, "3 waiting" while waiting downloads have no
            free slot yet, else "Idle"
        """
        stats = self.queue_manager.get_queue_statistics()
        active = stats.get("active", 0)
        pending = stats.get("pending", 0)
        if active:
            return tr("status_bar_downloading", active=active, total=active + pending)
        if pending and self.queue_manager.is_paused:
            return tr_count("status_bar_paused", pending)
        if pending:
            return tr_count("summary_waiting", pending)
        return tr("status_bar_idle")

    def _update_queue_status(self, *_args) -> None:
        """Refresh the queue state in the status bar. Runs on the GUI thread (queue signals)."""
        self.queue_status_label.setText(self.queue_status_text())

    def _download_again(self, url: str) -> None:
        """History "Download again": put the link into the Download tab and show it."""
        self.download_tab.set_url(url)
        self.tabs.setCurrentWidget(self.download_tab)

    def _update_tray_tooltip(self) -> None:
        """Refresh the tray tooltip. Runs on the GUI thread (queue signals)."""
        self.notification_manager.set_tray_tooltip(self.tray_tooltip_text())

    def _restore_window_state(self) -> None:
        """Restore window size from config."""
        self.showMaximized()
        logger.debug("Window opened maximized")

    def closeEvent(self, event) -> None:
        """
        Handle window close event.

        In tray mode (setting on and a tray icon visible) the window is
        only hidden, and downloads keep running. Otherwise, or after an
        explicit Quit, saves window size to config and quits the app.

        Args:
            event: Close event
        """
        if self._should_hide_to_tray():
            event.ignore()
            self.hide()
            self._show_tray_hint_once()
            logger.info("Window hidden to the system tray")
            return

        # Save window size
        size = self.size()
        self.config_manager.update_config(window_width=size.width(), window_height=size.height())

        logger.info("Application closing, window state saved")

        # Ask before quitting while queue downloads run. They are saved as
        # in progress and continue at the next start. A scheduled start is
        # not saved, so the question also says that it will not happen.
        question = self._close_question()
        if question is not None:
            title, message = question
            # The question runs a nested event loop: no scheduled start
            # while it is open.
            self.queue_scheduler.suspend()
            reply = QMessageBox.question(
                self,
                title,
                message,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )

            if reply == QMessageBox.No:
                self._quitting = False
                event.ignore()
                # The schedule goes on; start now if its time passed meanwhile.
                self.queue_scheduler.resume()
                return

        try:
            # The scheduled start ends with the app (the queue stays paused).
            self.queue_scheduler.stop()
            self.monitor_manager.stop()
            # Once the close is certain: save the download queue (running
            # downloads are saved as in-progress and resume next start), then
            # cancel the queue workers and wait for them, at most 4 s in total.
            self.queue_manager.shutdown()
            # Info, playlist and subtitle fetches cannot be cancelled. One
            # that still runs would be destroyed with the window.
            note_threads_left_running(self.download_tab.running_threads() + len(self.monitor_manager.running_threads()))

            # Remove the tray icon now, so no stale icon stays in the tray.
            self.notification_manager.hide_tray_icon()
        except Exception:  # noqa: BLE001 - quitting must not depend on cleanup
            logger.exception("Error during shutdown; quitting anyway")
        finally:
            event.accept()
            # src/app.py turns off quit-on-last-window-closed, so hiding to
            # the tray, or closing a dialog while the window is hidden, does
            # not end the app. Quit the event loop here instead, also when
            # cleanup failed: otherwise a hidden process would stay behind.
            # Outside exec() this call does nothing.
            QApplication.quit()

    def _open_monitor_dialog(self) -> None:
        """Open the "Monitor channels..." dialog."""
        MonitorDialog(self.monitor_manager, self.config_manager, self).exec()

    def _on_monitor_message(self, text: str, warning: bool) -> None:
        """Show a monitor result in the activity log and the status bar."""
        log = self.download_tab.log_widget
        (log.append_warning if warning else log.append_info)(text)
        if not warning:
            show_status(self, text)

    def _close_question(self) -> tuple[str, str] | None:
        """
        Title and text of the question before quitting, or None to quit at once.

        Asks while downloads run, or while a scheduled start waits. With
        both, one question covers both.
        """
        target = self.queue_scheduler.scheduled_for
        schedule_note = tr("msg_scheduled_start_lost", time=ltr(f"{target:%H:%M}")) if target else ""
        if self.queue_manager.workers:
            message = tr("msg_download_in_progress_exit")
            if schedule_note:
                message = f"{message}\n\n{schedule_note}"
            return tr("dialog_download_in_progress"), message
        if schedule_note:
            return tr("dialog_scheduled_start_pending"), f"{schedule_note}\n\n{tr('msg_quit_anyway')}"
        return None

    def _apply_theme(self) -> None:
        """Apply the saved theme (dark or light) to the whole application."""
        mode = ThemeMode.from_value(getattr(self.config_manager.get_config(), "theme", ThemeMode.DARK.value))
        self.theme_manager.text_scale = getattr(self.config_manager.get_config(), "text_scale", 100)
        self.theme_manager.apply_theme(mode)
        logger.info(f"Theme applied: {mode.value}")

    def _schedule_fit_minimum_size(self, _mode: str = "") -> None:
        """Fit the minimum size once the layouts know the new text size."""
        QTimer.singleShot(0, self._fit_minimum_size)

    def _fit_minimum_size(self) -> None:
        """
        Keep the content from clipping with larger text.

        At 100% the minimum stays WINDOW_MIN_WIDTH x WINDOW_MIN_HEIGHT. With
        larger text the minimum grows to what the tabs need, but never beyond
        the screen.
        """
        width, height = WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT
        if self.theme_manager.text_scale > 100:
            hint = self.tabs.minimumSizeHint()
            frame = self.size() - self.tabs.size()
            width = max(width, hint.width() + frame.width())
            height = max(height, hint.height() + frame.height())
            screen = self.screen()
            if screen is not None:
                available = screen.availableGeometry()
                width, height = min(width, available.width()), min(height, available.height())
        self.setMinimumSize(QSize(width, height))

    def _apply_rtl_layout(self) -> None:
        """Apply the layout direction of the UI language (RTL for Hebrew, Persian, Urdu, Yiddish)."""
        from PySide6.QtWidgets import QApplication

        lang = self.translation_manager.get_language()

        if self.translation_manager.is_rtl():
            # Hebrew, Persian, Urdu, Yiddish: Right-to-Left
            QApplication.instance().setLayoutDirection(Qt.RightToLeft)
            logger.info(f"RTL layout applied for {lang}")
        else:
            # Left-to-Right
            QApplication.instance().setLayoutDirection(Qt.LeftToRight)
            logger.info("LTR layout applied")
        self._install_qt_translator(lang)

    def _install_qt_translator(self, lang: str) -> None:
        """
        Load Qt's own texts for the language (OK, Cancel, Yes, No in message boxes).

        Qt draws the standard buttons from its own translation files, not from
        ours. Without this, a Hebrew message box has an English "OK" button.
        The file is ``qtbase_<lang>.qm``; a language without one keeps Qt's English.
        """
        app = QApplication.instance()
        old = getattr(self, "_qt_translator", None)
        if old is not None:
            app.removeTranslator(old)
            self._qt_translator = None
        if lang == "en":
            return

        folders = [QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)]
        bundle = getattr(sys, "_MEIPASS", None)
        if bundle:
            folders.append(str(Path(bundle) / "PySide6" / "Qt" / "translations"))
        try:
            import PySide6

            folders.append(str(Path(PySide6.__file__).parent / "Qt" / "translations"))
        except ImportError:
            pass

        translator = QTranslator(self)
        for folder in folders:
            if translator.load(f"qtbase_{lang}", folder):
                app.installTranslator(translator)
                self._qt_translator = translator
                logger.info(f"Qt texts for {lang} loaded from {folder}")
                return
        logger.info(f"qtbase_{lang}.qm not found; standard buttons stay in English")
