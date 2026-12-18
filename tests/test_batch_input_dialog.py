"""
Tests for the batch link dialog: what the user pastes, imports and accepts.

File and message dialogs are replaced with mocks, so no test shows a window
or reads outside ``tmp_path``.
"""

from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

from src.ui import batch_input_dialog as bd_module
from src.ui.batch_input_dialog import MAX_INVALID_SHOWN, BatchInputDialog, split_urls
from src.utils.translations import get_translation_manager, tr, tr_count

GOOD_1 = "https://www.youtube.com.example.net/watch?v=aaaaaaaaaaa"
GOOD_2 = "https://other.example.net/video/2"
BAD = "not a link"


@pytest.fixture(autouse=True)
def force_english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


@pytest.fixture
def dialog(qtbot):
    dlg = BatchInputDialog()
    qtbot.addWidget(dlg)
    return dlg


class TestSplitUrls:
    def test_empty_text(self):
        assert split_urls("") == ([], [])

    def test_blank_lines_are_ignored(self):
        assert split_urls(f"\n\n  \n{GOOD_1}\n\n") == ([GOOD_1], [])

    def test_valid_and_invalid_with_line_numbers(self):
        valid, invalid = split_urls(f"{GOOD_1}\n{BAD}\n\n{GOOD_2}\n  x y  ")
        assert valid == [GOOD_1, GOOD_2]
        assert invalid == [(2, BAD), (5, "x y")]

    def test_lines_are_stripped(self):
        assert split_urls(f"   {GOOD_1}   ")[0] == [GOOD_1]

    def test_crlf_lines(self):
        assert split_urls(f"{GOOD_1}\r\n{GOOD_2}\r\n")[0] == [GOOD_1, GOOD_2]


class TestLiveCount:
    def test_starts_empty_with_ok_disabled(self, dialog):
        assert dialog.count_label.text() == tr("label_batch_counts", valid=0, invalid=0)
        assert not dialog.ok_btn.isEnabled()

    def test_typing_updates_count_and_enables_ok(self, dialog):
        dialog.url_text.setPlainText(f"{GOOD_1}\n{BAD}")
        assert dialog.count_label.text() == tr("label_batch_counts", valid=1, invalid=1)
        assert dialog.ok_btn.isEnabled()

    def test_only_invalid_lines_keep_ok_disabled(self, dialog):
        dialog.url_text.setPlainText(BAD)
        assert not dialog.ok_btn.isEnabled()

    def test_editing_hides_old_feedback(self, qtbot, dialog):
        dialog.show()
        qtbot.waitExposed(dialog)
        dialog._validate_urls()
        assert dialog.feedback_label.isVisible()
        dialog.url_text.setPlainText(GOOD_1)
        assert not dialog.feedback_label.isVisible()


class TestValidateButton:
    def test_empty_asks_for_a_link(self, dialog):
        dialog.validate_btn.click()
        assert dialog.feedback_label.text() == tr("msg_enter_at_least_one_url")
        assert dialog.feedback_label.property("labelStyle") == "error"

    def test_all_valid_is_a_success_message(self, dialog):
        dialog.url_text.setPlainText(f"{GOOD_1}\n{GOOD_2}")
        dialog.validate_btn.click()
        assert dialog.feedback_label.text() == tr_count("msg_all_urls_valid", 2)
        assert dialog.feedback_label.property("labelStyle") == "success"

    def test_invalid_lines_are_listed_with_their_numbers(self, dialog):
        dialog.url_text.setPlainText(f"{GOOD_1}\n{BAD}")
        dialog.validate_btn.click()
        text = dialog.feedback_label.text()
        assert tr("text_line_number", line=2, text=BAD) in text
        assert dialog.feedback_label.property("labelStyle") == "error"

    def test_long_invalid_list_is_cut(self, dialog):
        count = MAX_INVALID_SHOWN + 3
        dialog.url_text.setPlainText("\n".join(f"bad {i}" for i in range(count)))
        dialog.validate_btn.click()
        text = dialog.feedback_label.text()
        assert tr("text_line_number", line=MAX_INVALID_SHOWN, text=f"bad {MAX_INVALID_SHOWN - 1}") in text
        assert f"bad {MAX_INVALID_SHOWN}" not in text
        assert tr_count("text_and_more", 3) in text


class TestClearAndImport:
    def test_clear_button_empties_the_field(self, dialog):
        dialog.url_text.setPlainText(GOOD_1)
        dialog.clear_btn.click()
        assert dialog.url_text.toPlainText() == ""

    def test_import_fills_an_empty_field(self, dialog, tmp_path):
        path = tmp_path / "links.txt"
        path.write_text(f"{GOOD_1}\n{GOOD_2}\n", encoding="utf-8")
        with patch.object(bd_module.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            dialog.import_btn.click()
        assert split_urls(dialog.url_text.toPlainText())[0] == [GOOD_1, GOOD_2]

    def test_import_appends_to_existing_text(self, dialog, tmp_path):
        path = tmp_path / "links.txt"
        path.write_text(GOOD_2, encoding="utf-8")
        dialog.url_text.setPlainText(GOOD_1)
        with patch.object(bd_module.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            dialog.import_btn.click()
        assert split_urls(dialog.url_text.toPlainText())[0] == [GOOD_1, GOOD_2]

    def test_cancelled_file_dialog_changes_nothing(self, dialog):
        dialog.url_text.setPlainText(GOOD_1)
        with patch.object(bd_module.QFileDialog, "getOpenFileName", return_value=("", "")):
            dialog.import_btn.click()
        assert dialog.url_text.toPlainText() == GOOD_1

    def test_unreadable_file_shows_an_error_and_keeps_the_text(self, dialog, tmp_path):
        missing = tmp_path / "missing.txt"
        dialog.url_text.setPlainText(GOOD_1)
        with (
            patch.object(bd_module.QFileDialog, "getOpenFileName", return_value=(str(missing), "")),
            patch.object(bd_module.QMessageBox, "critical") as critical,
        ):
            dialog.import_btn.click()
        critical.assert_called_once()
        assert critical.call_args.args[1] == tr("dialog_import_error")
        assert dialog.url_text.toPlainText() == GOOD_1


class TestAccept:
    def test_empty_shows_feedback_and_stays_open(self, dialog):
        dialog._accept_urls()
        assert dialog.feedback_label.text() == tr("msg_enter_at_least_one_url")
        assert dialog.result() != QDialog.DialogCode.Accepted
        assert dialog.get_urls() == []

    def test_only_invalid_lines_stay_open(self, dialog):
        dialog.url_text.setPlainText(BAD)
        dialog._accept_urls()
        assert dialog.feedback_label.text() == tr("msg_no_valid_urls_found")
        assert dialog.get_urls() == []

    def test_all_valid_is_accepted_without_a_question(self, dialog):
        dialog.url_text.setPlainText(f"{GOOD_1}\n{GOOD_2}")
        with patch.object(bd_module.QMessageBox, "question") as question:
            dialog.ok_btn.click()
        question.assert_not_called()
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.get_urls() == [GOOD_1, GOOD_2]

    def test_invalid_lines_ask_and_yes_keeps_only_the_valid_ones(self, dialog):
        dialog.url_text.setPlainText(f"{GOOD_1}\n{BAD}\n{GOOD_2}")
        with patch.object(bd_module.QMessageBox, "question", return_value=QMessageBox.Yes) as question:
            dialog.ok_btn.click()
        question.assert_called_once()
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.get_urls() == [GOOD_1, GOOD_2]

    def test_invalid_lines_ask_and_no_stays_open(self, dialog):
        dialog.url_text.setPlainText(f"{GOOD_1}\n{BAD}")
        with patch.object(bd_module.QMessageBox, "question", return_value=QMessageBox.No):
            dialog.ok_btn.click()
        assert dialog.result() != QDialog.DialogCode.Accepted
        assert dialog.get_urls() == []

    def test_cancel_rejects(self, dialog):
        dialog.url_text.setPlainText(GOOD_1)
        dialog.cancel_btn.click()
        assert dialog.result() == QDialog.DialogCode.Rejected
        assert dialog.get_urls() == []
