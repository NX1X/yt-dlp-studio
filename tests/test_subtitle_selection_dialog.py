"""
Tests for the subtitle language picker dialog.

The confirmation question is replaced with a mock, so no test shows a
message box.
"""

from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QMessageBox

from src.ui import subtitle_selection_dialog as sd_module
from src.ui.display_format import strip_isolates
from src.ui.subtitle_selection_dialog import SubtitleSelectionDialog
from src.utils.translations import get_translation_manager, tr

SUBS = {
    "en": {"name": "English", "auto": False},
    "de": {"name": "German", "auto": True},
    "fr": "French",
}


@pytest.fixture(autouse=True)
def force_english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


@pytest.fixture
def dialog(qtbot):
    dlg = SubtitleSelectionDialog(SUBS)
    qtbot.addWidget(dlg)
    return dlg


def _rows(dlg):
    return [dlg.subtitle_list.item(i) for i in range(dlg.subtitle_list.count())]


def _check(dlg, *codes):
    for item in _rows(dlg):
        if item.data(Qt.ItemDataRole.UserRole) in codes:
            item.setCheckState(Qt.CheckState.Checked)


class TestRows:
    def test_one_unchecked_row_per_language(self, dialog):
        assert [i.data(Qt.ItemDataRole.UserRole) for i in _rows(dialog)] == ["en", "de", "fr"]
        assert all(i.checkState() == Qt.CheckState.Unchecked for i in _rows(dialog))

    def test_row_texts(self, dialog):
        texts = [strip_isolates(i.text()) for i in _rows(dialog)]
        assert texts == [
            "English (en)",
            f"German (de) - {tr('text_auto_generated')}",
            "French (fr)",
        ]

    def test_missing_name_falls_back_to_the_code(self):
        assert strip_isolates(SubtitleSelectionDialog._item_text("xx", {})) == "xx (xx)"


class TestSelection:
    def test_select_all_and_none(self, dialog):
        dialog._select_all()
        assert all(i.checkState() == Qt.CheckState.Checked for i in _rows(dialog))
        dialog._deselect_all()
        assert all(i.checkState() == Qt.CheckState.Unchecked for i in _rows(dialog))

    def test_clicking_the_row_text_toggles_it(self, qtbot, dialog):
        item = _rows(dialog)[0]
        dialog._toggle_item(item)
        assert item.checkState() == Qt.CheckState.Checked
        qtbot.waitUntil(lambda: dialog._changed_in_click is None)  # the next click is a new click
        dialog._toggle_item(item)
        assert item.checkState() == Qt.CheckState.Unchecked

    def test_a_click_on_the_box_is_not_toggled_twice(self, dialog):
        item = _rows(dialog)[0]
        item.setCheckState(Qt.CheckState.Checked)  # Qt toggled the box: itemChanged
        dialog._toggle_item(item)  # the same click reaches itemClicked
        assert item.checkState() == Qt.CheckState.Checked

    def test_search_hides_other_rows_and_clearing_shows_all(self, dialog):
        dialog.search_input.setText("ger")
        assert [i.isHidden() for i in _rows(dialog)] == [True, False, True]
        dialog.search_input.setText("  ")
        assert [i.isHidden() for i in _rows(dialog)] == [False, False, False]

    def test_search_finds_by_code(self, dialog):
        dialog.search_input.setText("(fr)")
        assert [i.isHidden() for i in _rows(dialog)] == [True, True, False]


class TestConfirm:
    def test_ok_emits_the_checked_codes_in_list_order(self, qtbot, dialog):
        _check(dialog, "fr", "en")
        with qtbot.waitSignal(dialog.subtitles_selected) as blocker:
            dialog._on_ok_clicked()
        assert blocker.args == [["en", "fr"]]
        assert dialog.get_selected_languages() == ["en", "fr"]
        assert dialog.result() == QDialog.DialogCode.Accepted

    def test_hidden_checked_rows_still_count(self, dialog):
        _check(dialog, "de")
        dialog.search_input.setText("french")
        dialog._on_ok_clicked()
        assert dialog.get_selected_languages() == ["de"]

    def test_nothing_checked_asks_and_no_stays_open(self, qtbot, dialog):
        with (
            patch.object(sd_module.QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as question,
            qtbot.assertNotEmitted(dialog.subtitles_selected),
        ):
            dialog._on_ok_clicked()
        question.assert_called_once()
        assert dialog.result() != QDialog.DialogCode.Accepted
        assert dialog.get_selected_languages() == []

    def test_nothing_checked_and_yes_emits_an_empty_list(self, qtbot, dialog):
        with patch.object(sd_module.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            with qtbot.waitSignal(dialog.subtitles_selected) as blocker:
                dialog._on_ok_clicked()
        assert blocker.args == [[]]
        assert dialog.result() == QDialog.DialogCode.Accepted


class TestNoSubtitles:
    @pytest.mark.parametrize("subs", [{}, None])
    def test_empty_dialog_has_no_rows_and_ok_is_disabled(self, qtbot, subs):
        dlg = SubtitleSelectionDialog(subs)
        qtbot.addWidget(dlg)
        assert dlg.subtitle_list.count() == 0
        ok = next(b for b in dlg.findChildren(sd_module.QPushButton) if b.text() == tr("button_use_selected_languages"))
        assert not ok.isEnabled()
