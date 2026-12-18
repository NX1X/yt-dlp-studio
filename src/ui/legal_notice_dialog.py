"""
One-time legal notice for YT-DLP Studio.

Shown at the first start, and once after an upgrade from a version that had no
notice. The answer is saved as ``legal_notice_accepted`` in the app config.
Closing the dialog with Esc or the window button does not count as an answer,
so the notice returns at the next start.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..backend.config_manager import ConfigManager
from ..utils.logger import get_logger
from ..utils.translations import get_translation_manager, tr
from .about_tab import DISCLAIMER_URL

logger = get_logger()


class LegalNoticeDialog(QDialog):
    """Modal dialog with the short legal text, a link and one button."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("dialog_legal_notice_title"))
        self.setModal(True)
        self.setMinimumWidth(460)
        if get_translation_manager().is_rtl():
            self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        text = QLabel(tr("text_legal_notice"))
        text.setWordWrap(True)
        layout.addWidget(text)

        link = QLabel(f'<a href="{DISCLAIMER_URL}">{tr("link_legal_full_text")}</a>')
        link.setTextFormat(Qt.TextFormat.RichText)
        link.setOpenExternalLinks(True)
        layout.addWidget(link)

        row = QHBoxLayout()
        row.addStretch()
        self.understand_button = QPushButton(tr("button_legal_understand"))
        self.understand_button.setDefault(True)
        self.understand_button.clicked.connect(self.accept)
        row.addWidget(self.understand_button)
        layout.addLayout(row)


def show_legal_notice_once(parent: QWidget | None, config_manager: ConfigManager) -> bool:
    """
    Show the notice unless the user already accepted it.

    Returns:
        True if the dialog was shown and accepted, False otherwise
    """
    if config_manager.get_config().legal_notice_accepted:
        return False
    dialog = LegalNoticeDialog(parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        logger.info("Legal notice closed without an answer; it will show again")
        return False
    config_manager.update_config(legal_notice_accepted=True)
    logger.info("Legal notice accepted")
    return True
