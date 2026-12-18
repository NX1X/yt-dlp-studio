"""
"Monitor channels..." dialog of the Queue tab.

Lists the monitored channels and playlists, with the time of the last and the
next check and the last error. The user can add, remove, turn on or off and
check at once. All work is done by ``ChannelMonitorManager``; this dialog only
shows its state. See ``backend/channel_monitor_manager.py``.
"""

from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..backend.channel_monitor import Monitor, valid_monitor_url
from ..backend.channel_monitor_manager import ChannelMonitorManager
from ..backend.download_presets import load_presets
from ..models.app_config import MONITOR_INTERVALS
from ..utils.translations import tr
from .display_format import ltr

COL_NAME, COL_PRESET, COL_LAST, COL_NEXT, COL_STATUS = range(5)

_INTERVAL_KEYS = {
    30: "monitor_interval_30",
    60: "monitor_interval_60",
    360: "monitor_interval_360",
    1440: "monitor_interval_1440",
}


def _local_text(value: datetime | None) -> str:
    """A time for the table, in the local time zone. Digits stay left to right."""
    if value is None:
        return tr("monitor_never")
    return ltr(value.astimezone().strftime("%Y-%m-%d %H:%M"))


class MonitorDialog(QDialog):
    """Add, remove and check monitored channels and playlists."""

    # How often the "next check" and "checking" texts are refreshed, in ms
    REFRESH_MS = 30_000

    def __init__(self, manager: ChannelMonitorManager, config_manager, parent=None):
        """
        Args:
            manager: The ChannelMonitorManager that owns the monitors
            config_manager: ConfigManager (presets and the check interval)
            parent: Parent widget
        """
        super().__init__(parent)
        self.manager = manager
        self.config_manager = config_manager
        self.setWindowTitle(tr("dialog_monitor_title"))
        self.setMinimumSize(760, 420)
        layout = QVBoxLayout(self)

        hint = QLabel(tr("monitor_hint"))
        hint.setWordWrap(True)
        hint.setProperty("labelStyle", "secondary")
        layout.addWidget(hint)

        # Add row
        add_row = QHBoxLayout()
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText(tr("monitor_placeholder_url"))
        self.url_input.setLayoutDirection(Qt.LeftToRight)
        self.url_input.setAccessibleName(tr("monitor_label_url"))
        self.url_input.returnPressed.connect(self._on_add_clicked)
        self.preset_combo = QComboBox()
        self.preset_combo.setAccessibleName(tr("monitor_label_preset"))
        self.preset_combo.setToolTip(tr("monitor_tooltip_preset"))
        self.add_button = QPushButton(tr("monitor_button_add"))
        self.add_button.clicked.connect(self._on_add_clicked)
        add_row.addWidget(self.url_input, 1)
        add_row.addWidget(QLabel(tr("monitor_label_preset")))
        add_row.addWidget(self.preset_combo)
        add_row.addWidget(self.add_button)
        layout.addLayout(add_row)

        self.last_checkbox = QCheckBox(tr("monitor_checkbox_last5"))
        self.last_checkbox.setToolTip(tr("monitor_tooltip_last5"))
        layout.addWidget(self.last_checkbox)

        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setProperty("labelStyle", "error")
        self.error_label.hide()
        layout.addWidget(self.error_label)

        # Table
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            [
                tr("monitor_column_name"),
                tr("monitor_column_preset"),
                tr("monitor_column_last"),
                tr("monitor_column_next"),
                tr("monitor_column_status"),
            ]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_STATUS, QHeaderView.Stretch)
        for column in (COL_PRESET, COL_LAST, COL_NEXT):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self.table, 1)

        # Row buttons and the interval
        buttons = QHBoxLayout()
        self.check_button = QPushButton(tr("monitor_button_check_now"))
        self.check_button.clicked.connect(self._on_check_clicked)
        self.toggle_button = QPushButton(tr("monitor_button_disable"))
        self.toggle_button.clicked.connect(self._on_toggle_clicked)
        self.remove_button = QPushButton(tr("button_remove"))
        self.remove_button.setProperty("buttonStyle", "danger")
        self.remove_button.clicked.connect(self._on_remove_clicked)
        buttons.addWidget(self.check_button)
        buttons.addWidget(self.toggle_button)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)
        interval_label = QLabel(tr("monitor_label_interval"))
        self.interval_combo = QComboBox()
        interval_label.setBuddy(self.interval_combo)
        for minutes in MONITOR_INTERVALS:
            self.interval_combo.addItem(tr(_INTERVAL_KEYS[minutes]), minutes)
        buttons.addWidget(interval_label)
        buttons.addWidget(self.interval_combo)
        layout.addLayout(buttons)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        self.close_button = QPushButton(tr("button_close"))
        self.close_button.clicked.connect(self.accept)
        close_row.addWidget(self.close_button)
        layout.addLayout(close_row)

        self._load_presets()
        self._select_interval()
        self.interval_combo.currentIndexChanged.connect(self._on_interval_changed)
        self.manager.monitors_changed.connect(self.refresh)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(self.REFRESH_MS)
        self.refresh()

    # ---------- showing state ----------

    def _load_presets(self) -> None:
        self.preset_combo.clear()
        self.preset_combo.addItem(tr("monitor_preset_default"), "")
        for preset in load_presets(self.config_manager.get_config()):
            self.preset_combo.addItem(preset.name, preset.name)

    def _select_interval(self) -> None:
        index = self.interval_combo.findData(self.manager.interval_minutes)
        self.interval_combo.setCurrentIndex(max(0, index))

    def refresh(self) -> None:
        """Fill the table from the manager. Keeps the selected monitor."""
        selected = self._selected_id()
        monitors = self.manager.monitors
        self.table.setRowCount(len(monitors))
        for row, monitor in enumerate(monitors):
            name = monitor.name or monitor.url
            values = [
                name,
                monitor.preset or tr("monitor_preset_default"),
                _local_text(self.manager.last_check(monitor)) if monitor.last_check else tr("monitor_never"),
                _local_text(self.manager.next_check(monitor)) if monitor.enabled else "-",
                self._status_text(monitor),
            ]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == COL_NAME:
                    item.setData(Qt.UserRole, monitor.id)
                    item.setToolTip(monitor.url)
                elif column == COL_STATUS:
                    item.setToolTip(text)
                self.table.setItem(row, column, item)
            if monitor.id == selected:
                self.table.selectRow(row)
        self._update_buttons()

    def _status_text(self, monitor: Monitor) -> str:
        if self.manager.busy_id == monitor.id:
            return tr("monitor_status_checking")
        if not monitor.enabled:
            return tr("monitor_status_disabled")
        if monitor.last_error:
            return tr("monitor_status_error", error=monitor.last_error)
        if not monitor.seeded:
            return tr("monitor_status_waiting")
        return tr("monitor_status_ok")

    def _selected_id(self) -> str | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        item = self.table.item(rows[0].row(), COL_NAME)
        return item.data(Qt.UserRole) if item else None

    def _selected_monitor(self) -> Monitor | None:
        monitor_id = self._selected_id()
        return self.manager.store.find(monitor_id) if monitor_id else None

    def _update_buttons(self) -> None:
        monitor = self._selected_monitor()
        has = monitor is not None
        self.check_button.setEnabled(has)
        self.remove_button.setEnabled(has)
        self.toggle_button.setEnabled(has)
        enabled = monitor.enabled if monitor else True
        self.toggle_button.setText(tr("monitor_button_disable" if enabled else "monitor_button_enable"))

    # ---------- actions ----------

    def _show_error(self, key: str | None) -> None:
        if key is None:
            self.error_label.hide()
            return
        self.error_label.setText(tr(key))
        self.error_label.show()

    def _on_add_clicked(self) -> None:
        url = self.url_input.text().strip()
        if not valid_monitor_url(url):
            self._show_error("monitor_error_url")
            return
        monitor = self.manager.add_monitor(
            url,
            preset=self.preset_combo.currentData() or "",
            first_last_n=5 if self.last_checkbox.isChecked() else 0,
        )
        if monitor is None:
            self._show_error("monitor_error_duplicate")
            return
        self._show_error(None)
        self.url_input.clear()
        self.last_checkbox.setChecked(False)

    def _on_check_clicked(self) -> None:
        monitor = self._selected_monitor()
        if monitor is not None:
            self.manager.check_now(monitor.id)

    def _on_toggle_clicked(self) -> None:
        monitor = self._selected_monitor()
        if monitor is not None:
            self.manager.set_enabled(monitor.id, not monitor.enabled)

    def _on_remove_clicked(self) -> None:
        monitor = self._selected_monitor()
        if monitor is None:
            return
        reply = QMessageBox.question(
            self,
            tr("dialog_monitor_title"),
            tr("monitor_confirm_remove", name=monitor.name or monitor.url),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            self.manager.remove_monitor(monitor.id)

    def _on_interval_changed(self) -> None:
        minutes = self.interval_combo.currentData()
        if minutes is not None:
            self.config_manager.update_config(monitor_interval_minutes=minutes)
            self.refresh()
