"""Offline versions of the manual release checks.

Each test covers one step of the hand test: Hebrew subtitle notices, the
close prompt during a download, old settings and history files after an
update, and the 720p format string. YoutubeDL is faked; no network is used
and no real app data folder is touched.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QMessageBox, QSystemTrayIcon

import src.backend.history_manager as hm_module
import src.ui.main_window as mw_module
from src.backend import yt_dlp_wrapper as mod
from src.backend.config_manager import ConfigManager
from src.backend.download_options import DownloadOptions
from src.backend.download_worker import download_options_for
from src.backend.format_handler import FormatHandler
from src.models.download_task import DownloadTask
from src.utils.translations import TRANSLATIONS, get_translation_manager

from .test_download_characterization import DENO_PATH, FFMPEG_DIR, URL, _capped, _RecordingYDL, _write_output

_HEBREW = re.compile(r"[֐-׿]")


@pytest.fixture
def language():
    """Switch the UI language for one test and switch back to English."""
    manager = get_translation_manager()
    manager.set_language("en")
    yield manager.set_language
    manager.set_language("en")


@pytest.fixture
def fake_ydl(monkeypatch):
    _RecordingYDL.runs = []
    monkeypatch.setattr(mod, "YoutubeDL", _RecordingYDL)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_ffmpeg_location", lambda self: FFMPEG_DIR)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_deno_location", lambda self: DENO_PATH)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    return _RecordingYDL


# ---------- subtitle notices in Hebrew ----------


def _download_with_subtitles(tmp_path, info, **kwargs):
    _RecordingYDL.extract = staticmethod(lambda ydl, url: _write_output(ydl, info=info))
    messages: list[str] = []
    wrapper = mod.YtDlpWrapper(log_callback=messages.append)
    options = DownloadOptions(
        url=URL, output_dir=str(tmp_path), format_string="best", download_subtitles=True, **kwargs
    )
    assert wrapper.download(options)
    return messages


def test_missing_subtitle_notice_is_hebrew_in_hebrew_ui(fake_ydl, language, tmp_path):
    language("he")
    info = {"subtitles": {"en": [{"ext": "vtt"}]}}
    (message,) = _download_with_subtitles(tmp_path, info, subtitle_languages="en,fr")
    # The Hebrew text may carry a direction mark at the end, so check "in".
    assert TRANSLATIONS["he"]["log_subs_languages_missing"].format(langs="fr") in message
    assert _HEBREW.search(message)
    assert message != TRANSLATIONS["en"]["log_subs_languages_missing"].format(langs="fr")


def test_no_subtitles_notice_is_hebrew_in_hebrew_ui(fake_ydl, language, tmp_path):
    language("he")
    (message,) = _download_with_subtitles(tmp_path, {}, subtitle_languages="en")
    assert TRANSLATIONS["he"]["log_subs_none_available"] in message
    assert _HEBREW.search(message)
    assert message != TRANSLATIONS["en"]["log_subs_none_available"]


# ---------- close prompt during a download ----------


@pytest.fixture
def make_window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    monkeypatch.setattr(mw_module, "APP_DATA_DIR", tmp_path)
    monkeypatch.setattr(hm_module, "APP_DATA_DIR", tmp_path)
    monkeypatch.setattr(mw_module.QApplication, "quit", MagicMock())
    out_dir = tmp_path / "downloads"
    out_dir.mkdir()
    manager = ConfigManager(config_path=tmp_path / "config.json")
    manager.load_config()
    manager.update_config(output_directory=str(out_dir))
    windows = []

    def _make():
        window = mw_module.MainWindow(manager)
        qtbot.addWidget(window)
        window.queue_manager.shutdown = MagicMock(wraps=window.queue_manager.shutdown)
        windows.append(window)
        return window

    yield _make
    for window in windows:
        window.notification_manager.hide_tray_icon()


def test_close_during_download_asks_and_cancel_keeps_it_running(make_window, language):
    window = make_window()
    worker = MagicMock()
    window.queue_manager.workers[1] = worker

    with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as question:
        assert window.close() is False

    question.assert_called_once()
    assert question.call_args.args[1:3] == (
        TRANSLATIONS["en"]["dialog_download_in_progress"],
        TRANSLATIONS["en"]["msg_download_in_progress_exit"],
    )
    window.queue_manager.shutdown.assert_not_called()
    worker.cancel.assert_not_called()
    assert window.queue_manager.workers == {1: worker}
    window.queue_manager.workers.clear()  # pytest-qt closes the window at teardown


def test_close_during_download_in_hebrew_asks_in_hebrew(make_window, language):
    language("he")
    window = make_window()
    window.queue_manager.workers[1] = MagicMock()

    with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as question:
        window.close()

    title, text = question.call_args.args[1:3]
    assert TRANSLATIONS["he"]["dialog_download_in_progress"] in title
    assert TRANSLATIONS["he"]["msg_download_in_progress_exit"] in text
    assert _HEBREW.search(title)
    assert _HEBREW.search(text)
    window.queue_manager.workers.clear()  # pytest-qt closes the window at teardown


def test_close_during_download_confirmed_shuts_the_queue_down(make_window, language):
    window = make_window()
    window.queue_manager.workers[1] = MagicMock()

    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as question:
        assert window.close() is True

    question.assert_called_once()
    window.queue_manager.shutdown.assert_called_once()


def test_close_without_download_does_not_ask(make_window, language):
    window = make_window()
    with patch.object(QMessageBox, "question") as question:
        assert window.close() is True
    question.assert_not_called()


# ---------- an update keeps settings and history ----------


def test_old_settings_file_keeps_values_and_fills_new_ones(tmp_path):
    """A settings file from an older version has fewer keys."""
    path = tmp_path / "config.json"
    out_dir = tmp_path / "old downloads"
    out_dir.mkdir()
    path.write_text(
        json.dumps(
            {
                "output_directory": str(out_dir),
                "default_quality": "720p (HD)",
                "window_width": 1111,
                "window_height": 777,
                "last_url": "https://example.com/watch?v=abc",
            }
        ),
        encoding="utf-8",
    )
    config = ConfigManager(config_path=path).load_config()
    assert config.output_directory == str(out_dir)
    assert config.default_quality == "720p (HD)"
    assert (config.window_width, config.window_height) == (1111, 777)
    assert config.last_url == "https://example.com/watch?v=abc"
    # Keys added later take their defaults.
    assert config.close_to_tray is False
    assert config.theme == "dark"
    assert config.filename_template_preset == "title_quality"
    assert not path.with_name(path.name + ".bad").exists()


def test_old_history_file_loads_with_older_entry_shape(tmp_path, monkeypatch):
    """History entries from an older version have only the first keys."""
    monkeypatch.setattr(hm_module, "APP_DATA_DIR", tmp_path)
    old_entry = {
        "url": "https://example.com/watch?v=abc",
        "title": "Old clip",
        "quality": "Best Quality",
        "output_directory": str(tmp_path),
        "filename": "Old clip.mp4",
        "status": "completed",
        "timestamp": datetime(2026, 1, 2, 3, 4, 5).isoformat(),
        "file_size": 123,
    }
    history_file = tmp_path / "download_history.json"
    history_file.write_text(json.dumps({"max_entries": 1000, "entries": [old_entry]}), encoding="utf-8")

    manager = hm_module.HistoryManager()

    (entry,) = manager.history.entries
    assert entry.title == "Old clip"
    assert entry.file_size == 123
    assert entry.timestamp == datetime(2026, 1, 2, 3, 4, 5)
    assert entry.error_message == ""
    assert entry.platform == ""
    assert not history_file.with_name(history_file.name + ".bad").exists()
    # A save after the update keeps the old entry.
    assert manager.save() is True
    saved = json.loads(history_file.read_text(encoding="utf-8"))
    assert [e["title"] for e in saved["entries"]] == ["Old clip"]


# ---------- 720p ----------


def test_720p_maps_to_the_capped_format_string():
    assert FormatHandler.get_format_string("720p (HD)") == _capped(720)


def test_720p_chosen_in_hebrew_ui_maps_to_the_same_format_string(language):
    language("he")
    assert FormatHandler.get_format_string(TRANSLATIONS["he"]["quality_720p"]) == _capped(720)


def test_720p_task_reaches_yt_dlp_as_the_capped_format(fake_ydl, tmp_path):
    task = DownloadTask(url=URL, output_directory=str(tmp_path), quality="720p (HD)")
    options = download_options_for(task)
    fake_ydl.extract = staticmethod(lambda ydl, url: _write_output(ydl))
    assert mod.YtDlpWrapper().download(options)
    (run,) = fake_ydl.runs
    assert run["params"]["format"] == _capped(720)
