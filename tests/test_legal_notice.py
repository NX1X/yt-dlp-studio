"""The legal notice: the About text, the one-time dialog and the installer page."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog, QGroupBox

from src.backend.config_manager import ConfigManager
from src.ui import legal_notice_dialog as dialog_module
from src.ui.about_tab import DISCLAIMER_URL, AboutTab
from src.ui.legal_notice_dialog import LegalNoticeDialog, show_legal_notice_once
from src.utils.translations import get_translation_manager, tr

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def config_manager(tmp_path):
    manager = ConfigManager(config_path=tmp_path / "config.json")
    manager.load_config()
    return manager


@pytest.fixture(autouse=True)
def _english(qapp):
    manager = get_translation_manager()
    manager.set_language("en")
    yield
    manager.set_language("en")


def _fake_exec(monkeypatch, result):
    calls = []

    def fake_exec(self):
        calls.append(self)
        return result

    monkeypatch.setattr(LegalNoticeDialog, "exec", fake_exec)
    return calls


def test_new_config_has_not_accepted(config_manager):
    assert config_manager.get_config().legal_notice_accepted is False


def test_old_config_file_without_the_key_shows_the_notice(tmp_path, monkeypatch):
    first = ConfigManager(config_path=tmp_path / "config.json")
    first.load_config()
    data = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    data.pop("legal_notice_accepted", None)
    (tmp_path / "config.json").write_text(json.dumps(data), encoding="utf-8")
    upgraded = ConfigManager(config_path=tmp_path / "config.json")
    assert upgraded.load_config().legal_notice_accepted is False
    calls = _fake_exec(monkeypatch, QDialog.DialogCode.Accepted)
    assert show_legal_notice_once(None, upgraded) is True
    assert len(calls) == 1


def test_shown_once_saved_and_not_shown_again(config_manager, tmp_path, monkeypatch, qtbot):
    calls = _fake_exec(monkeypatch, QDialog.DialogCode.Accepted)
    assert show_legal_notice_once(None, config_manager) is True
    assert len(calls) == 1
    assert config_manager.get_config().legal_notice_accepted is True
    # Saved on disk: a new manager sees it.
    again = ConfigManager(config_path=tmp_path / "config.json")
    assert again.load_config().legal_notice_accepted is True
    assert show_legal_notice_once(None, again) is False
    assert len(calls) == 1


def test_closing_without_an_answer_is_not_saved(config_manager, monkeypatch):
    calls = _fake_exec(monkeypatch, QDialog.DialogCode.Rejected)
    assert show_legal_notice_once(None, config_manager) is False
    assert config_manager.get_config().legal_notice_accepted is False
    assert len(calls) == 1


def test_button_accepts_the_dialog(qtbot):
    dialog = LegalNoticeDialog()
    qtbot.addWidget(dialog)
    assert dialog.understand_button.text() == tr("button_legal_understand")
    dialog.understand_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_dialog_module_is_not_run_by_the_main_window():
    """The window must not open the dialog, so tests that build it never block."""
    text = (ROOT / "src" / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "legal_notice" not in text
    assert dialog_module.show_legal_notice_once is not None


@pytest.mark.parametrize("language", ["en", "he"])
def test_about_tab_has_the_legal_text_and_link(qtbot, language):
    get_translation_manager().set_language(language)
    tab = AboutTab()
    qtbot.addWidget(tab)
    html = " ".join(label.text() for label, _build in tab._rich_labels)
    assert DISCLAIMER_URL in html
    assert tr("link_legal_full_text") in html
    assert tr("text_legal_notice").replace('"', "&quot;") in html or tr("text_legal_notice") in html
    assert tr("group_about_legal") in [g.title() for g in tab.findChildren(QGroupBox)]


def test_hebrew_text_is_hebrew_and_differs_from_english():
    en = tr("text_legal_notice")
    get_translation_manager().set_language("he")
    he = tr("text_legal_notice")
    assert he != en
    assert re.search(r"[֐-׿]", he)
    assert re.search(r"[֐-׿]", tr("button_legal_understand"))


def test_installer_shows_the_notice_page_from_a_plain_text_file():
    iss = (ROOT / "packaging" / "installer.iss").read_bytes().decode("utf-8-sig")
    assert re.search(r"^InfoBeforeFile=disclaimer\.txt\r?$", iss, re.MULTILINE)
    notice = ROOT / "packaging" / "disclaimer.txt"
    raw = notice.read_bytes()
    raw.decode("ascii")
    assert b"as is" in raw
    assert DISCLAIMER_URL.encode() in raw
    assert not any(ch in notice.read_text(encoding="ascii") for ch in "\u2013\u2014")


def test_start_line_is_logged_before_the_notice():
    # CI waits for "started successfully" in the log; a modal notice before
    # it would stop the installer and package tests.
    from pathlib import Path

    src = Path(__file__).resolve().parent.parent.joinpath("src", "app.py").read_text(encoding="utf-8")
    assert src.index("started successfully") < src.index("show_legal_notice_once(self.main_window")
    assert "QTimer.singleShot(0, lambda: show_legal_notice_once" in src


def test_installer_notice_uses_the_section_numbers_of_disclaimer_md():
    notice = (ROOT / "packaging" / "disclaimer.txt").read_text(encoding="ascii")
    full = (ROOT / "DISCLAIMER.md").read_text(encoding="utf-8")
    headings = re.findall(r"^(\d+)\. (.+?)\r?$", notice, re.MULTILINE)
    assert headings
    for number, title in headings:
        assert f"## {number}. {title}" in full
