"""
Statistics dialog of the History tab.

Shows counts and sizes from the history: totals, per site and per month.
The numbers come from the history in memory (see backend/history_stats.py);
nothing is collected or sent. The count is one pass over the entries, so it
is fast also for thousands of entries.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
)

from ..backend.history_stats import HistoryStats, StatGroup, compute_history_stats
from ..utils.translations import tr, tr_count
from .display_format import ltr, size_text


def group_size_text(group: StatGroup) -> str:
    """Size of a group: "1.2 GB", "1.2 GB + unknown" or "Unknown".

    A group with no completed download shows an empty size.
    """
    size = size_text(group.size_bytes)
    if group.unknown_size and size:
        return tr("stats_size_partial", size=size)
    if group.unknown_size:
        return tr("text_unknown_label")
    return size


class HistoryStatsDialog(QDialog):
    """Read-only statistics of a list of history entries."""

    def __init__(self, entries, parent=None):
        """
        Args:
            entries: HistoryEntry objects (the whole history)
            parent: Parent widget
        """
        super().__init__(parent)
        self.stats: HistoryStats = compute_history_stats(entries)
        self.setWindowTitle(tr("history_statistics"))
        self.setMinimumSize(520, 460)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        if self.stats.total.downloads == 0:
            self.empty_label = QLabel(tr("stats_empty"))
            self.empty_label.setWordWrap(True)
            layout.addWidget(self.empty_label)
        else:
            self._add_totals(layout)
            self.tabs = QTabWidget()
            self.sites_table = self._make_table(tr("stats_col_site"), self.stats.sites, site_labels=True)
            self.months_table = self._make_table(tr("stats_col_month"), self.stats.months, site_labels=False)
            self.tabs.addTab(self.sites_table, tr("stats_tab_sites"))
            self.tabs.addTab(self.months_table, tr("stats_tab_months"))
            layout.addWidget(self.tabs, 1)

        buttons = QDialogButtonBox()
        self.close_button = buttons.addButton(tr("button_close"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_totals(self, layout: QVBoxLayout) -> None:
        total = self.stats.total
        form = QFormLayout()
        self.total_value = QLabel(str(total.downloads))
        self.completed_value = QLabel(str(total.completed))
        self.failed_value = QLabel(str(self.stats.failed))
        self.cancelled_value = QLabel(str(self.stats.cancelled))
        self.size_value = QLabel(group_size_text(total) or ltr("0 B"))
        form.addRow(tr("stat_total_downloads"), self.total_value)
        form.addRow(tr("stat_completed"), self.completed_value)
        form.addRow(tr("stat_failed"), self.failed_value)
        form.addRow(tr("stat_cancelled"), self.cancelled_value)
        form.addRow(tr("stat_total_downloaded"), self.size_value)
        layout.addLayout(form)
        if total.unknown_size:
            self.note_label = QLabel(tr_count("stats_size_note", total.unknown_size))
            self.note_label.setWordWrap(True)
            self.note_label.setProperty("labelStyle", "secondary")
            layout.addWidget(self.note_label)

    def _make_table(self, first_header: str, groups: list[StatGroup], site_labels: bool) -> QTableWidget:
        table = QTableWidget(len(groups), 3)
        table.setHorizontalHeaderLabels([first_header, tr("stats_col_downloads"), tr("col_size")])
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        table.setUpdatesEnabled(False)
        for row, group in enumerate(groups):
            name = (group.name or tr("text_unknown_label")) if site_labels else group.name
            cells = (ltr(name), str(group.downloads), group_size_text(group))
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                table.setItem(row, column, item)
        table.setUpdatesEnabled(True)
        return table
