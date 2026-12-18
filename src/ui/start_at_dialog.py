"""
"Start at..." dialog of the Queue tab.

The user picks a time of day (24-hour clock). The queue starts at that time
today, or tomorrow if the time already passed. See QueueScheduler.
"""

from datetime import datetime, time, timedelta

from PySide6.QtCore import Qt, QTime
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QTimeEdit, QVBoxLayout

from ..utils.translations import tr


class StartAtDialog(QDialog):
    """Ask for the time of the scheduled queue start."""

    def __init__(self, parent=None, initial: time | None = None):
        """
        Args:
            parent: Parent widget
            initial: Time shown first. Default: the next full hour.
        """
        super().__init__(parent)
        self.setWindowTitle(tr("dialog_start_at"))
        layout = QVBoxLayout(self)

        label = QLabel(tr("label_start_at_time"))
        layout.addWidget(label)

        if initial is None:
            next_hour = datetime.now().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            initial = next_hour.time()
        self.time_edit = QTimeEdit(QTime(initial.hour, initial.minute))
        self.time_edit.setDisplayFormat("HH:mm")
        # Digits read left to right also in the Hebrew UI.
        self.time_edit.setLayoutDirection(Qt.LeftToRight)
        self.time_edit.setToolTip(tr("tooltip_start_at_time"))
        label.setBuddy(self.time_edit)
        layout.addWidget(self.time_edit)

        hint = QLabel(tr("hint_start_at"))
        hint.setWordWrap(True)
        hint.setProperty("labelStyle", "secondary")
        layout.addWidget(hint)

        buttons = QDialogButtonBox()
        self.ok_button = buttons.addButton(tr("button_set_start_time"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.ok_button.setDefault(True)
        self.cancel_button = buttons.addButton(tr("button_cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_time(self) -> time:
        """The time the user picked (hours and minutes)."""
        value = self.time_edit.time()
        return time(value.hour(), value.minute())
