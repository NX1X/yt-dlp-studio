"""
Tests for the Download tab form: what the user fills in and what the queued
task holds, plus the Info look-ups.

Queue workers and look-up threads are replaced with mocks, so nothing starts
a thread or reaches the network. The tests set widgets through their public
attributes and check the task, the saved config and the signals, not the
order of the widgets.
"""

from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QMainWindow

import src.backend.queue_manager as qm_module
from src.backend.config_manager import ConfigManager
from src.backend.queue_manager import QueueManager
from src.ui import download_tab as dt_module
from src.ui.display_format import strip_isolates
from src.ui.download_tab import DownloadTab
from src.utils.translations import get_translation_manager, tr

VIDEO = "https://www.youtube.com.example.net/watch?v=aBcDeFgHiJk"
PLAYLIST = "https://www.youtube.com.example.net/playlist?list=PLsample123"


@pytest.fixture(autouse=True)
def force_english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


@pytest.fixture(autouse=True)
def fake_worker(monkeypatch):
    monkeypatch.setattr(qm_module, "DownloadWorker", lambda task: MagicMock(name="worker", task=task))


@pytest.fixture
def config_manager(tmp_path):
    out = tmp_path / "downloads"
    out.mkdir()
    manager = ConfigManager(config_path=tmp_path / "config.json")
    manager.load_config()
    manager.update_config(output_directory=str(out), last_url="")
    return manager


@pytest.fixture
def queue_manager():
    manager = QueueManager(max_concurrent=3)
    manager.pause_queue()
    return manager


@pytest.fixture
def tab(qtbot, config_manager, queue_manager):
    with patch.object(DownloadTab, "_auto_detect_clipboard_url"):
        widget = DownloadTab(config_manager, queue_manager)
    win = QMainWindow()
    win.setCentralWidget(widget)
    qtbot.addWidget(win)
    widget._window = win  # keep the status bar owner alive
    return widget


def _pick(combo, key):
    index = combo.findData(key)
    assert index >= 0, f"{key!r} is not offered"
    combo.setCurrentIndex(index)


class TestFormToTask:
    def test_defaults(self, tab):
        tab.url_input.setText(VIDEO)
        task = tab.submit(start_now=False)
        assert task.url == VIDEO
        assert task.audio_only is False
        assert task.quality == "Best Quality"
        assert task.video_container == "mp4"
        assert task.download_subtitles is False
        assert task.download_metadata is False
        assert task.download_comments is False
        assert task.speed_limit == 0
        assert task.auto_number_duplicates is True

    @pytest.mark.parametrize(
        ("key", "expected"),
        [("MKV (Matroska)", "mkv"), ("WebM", "webm"), ("Auto (Best Quality)", None)],
    )
    def test_video_container(self, tab, key, expected):
        tab.url_input.setText(VIDEO)
        _pick(tab.container_combo, key)
        assert tab.submit(start_now=False).video_container == expected

    def test_output_folder_comes_from_the_field(self, tab, tmp_path):
        folder = tmp_path / "other"
        folder.mkdir()
        tab.output_input.setText(str(folder))
        tab.url_input.setText(VIDEO)
        assert tab.submit(start_now=False).output_directory == str(folder)

    def test_audio_mode_uses_audio_qualities_and_format(self, tab):
        _pick(tab.download_type_combo, "audio")
        keys = [tab.quality_combo.itemData(i) for i in range(tab.quality_combo.count())]
        assert keys == ["Best Quality", "Audio 320kbps", "Audio 256kbps", "Audio 192kbps", "Audio 128kbps"]
        _pick(tab.quality_combo, "Audio 256kbps")
        _pick(tab.audio_format_combo, "FLAC (Lossless)")
        tab.url_input.setText(VIDEO)
        task = tab.submit(start_now=False)
        assert task.audio_only is True
        assert task.quality == "Audio 256kbps"
        assert task.audio_format == "flac"

    def test_switching_back_to_video_restores_video_qualities(self, tab):
        _pick(tab.download_type_combo, "audio")
        _pick(tab.download_type_combo, "video")
        keys = [tab.quality_combo.itemData(i) for i in range(tab.quality_combo.count())]
        assert "1080p (Full HD)" in keys
        assert not any(str(k).startswith("Audio") for k in keys)
        assert not tab.container_combo.isHidden()
        assert tab.audio_format_combo.isHidden()

    def test_every_option_checkbox_reaches_the_task(self, tab):
        tab.url_input.setText(VIDEO)
        tab.thumbnail_checkbox.setChecked(False)
        tab.metadata_checkbox.setChecked(True)
        tab.comments_checkbox.setChecked(True)
        tab.subtitles_checkbox.setChecked(True)
        tab.subtitle_langs_input.setText(" he, en ")
        tab.speed_limit_spinbox.setValue(250)
        task = tab.submit(start_now=False)
        assert task.download_thumbnail is False
        assert task.download_metadata is True
        assert task.download_comments is True
        assert task.download_subtitles is True
        assert task.subtitle_languages == "he, en"
        assert task.speed_limit == 250

    def test_empty_subtitle_languages_default_to_english(self, tab):
        tab.url_input.setText(VIDEO)
        tab.subtitles_checkbox.setChecked(True)
        tab.subtitle_langs_input.setText("   ")
        assert tab.submit(start_now=False).subtitle_languages == "en"

    def test_picked_subtitle_codes_travel_with_the_task(self, tab):
        tab.url_input.setText(VIDEO)
        tab.subtitles_checkbox.setChecked(True)
        tab.selected_subtitle_codes = ["de", "fr"]
        assert tab.submit(start_now=False).selected_subtitles == ["de", "fr"]

    def test_submit_saves_the_link_and_clears_the_field(self, tab, config_manager):
        tab.url_input.setText(f"  {VIDEO}  ")
        task = tab.submit(start_now=False)
        assert task.url == VIDEO
        assert config_manager.get_config().last_url == VIDEO
        assert tab.url_input.text() == ""

    def test_a_refused_submit_keeps_the_link_and_adds_nothing(self, tab, queue_manager, tmp_path):
        tab.output_input.setText(str(tmp_path / "missing"))
        tab.url_input.setText(VIDEO)
        assert tab.submit(start_now=False) is None
        assert tab.url_input.text() == VIDEO
        assert queue_manager.get_all_tasks() == []


class TestMoreOptionsSummary:
    def test_all_off_text(self, tab):
        tab.thumbnail_checkbox.setChecked(False)
        assert tab.more_section.summary_label.text() == tr("more_options_default")

    def test_each_switch_adds_a_part(self, tab):
        tab.thumbnail_checkbox.setChecked(True)
        tab.metadata_checkbox.setChecked(True)
        tab.comments_checkbox.setChecked(True)
        summary = strip_isolates(tab.more_section.summary_label.text())
        assert tr("checkbox_thumbnail_short") in summary
        assert tr("summary_metadata") in summary
        assert tr("checkbox_comments_short") in summary
        assert summary.count(", ") == 2

    def test_empty_language_field_shows_english(self, tab):
        tab.subtitles_checkbox.setChecked(True)
        tab.subtitle_langs_input.setText("")
        assert "en" in strip_isolates(tab.more_section.summary_label.text())

    def test_summary_follows_the_language_field(self, tab):
        tab.subtitles_checkbox.setChecked(True)
        tab.subtitle_langs_input.setText("de")
        assert strip_isolates(tab.more_section.summary_label.text()).startswith(
            strip_isolates(tr("summary_subtitles", langs="de"))
        )


class TestQualityFromConfig:
    def test_unknown_saved_quality_keeps_the_default(self, tab):
        tab._select_quality("9999p")
        assert tab.quality_combo.currentData() == "Best Quality"

    def test_empty_saved_quality_changes_nothing(self, tab):
        _pick(tab.quality_combo, "480p (SD)")
        tab._select_quality("")
        assert tab.quality_combo.currentData() == "480p (SD)"

    def test_old_config_with_a_label_still_selects(self, tab):
        tab._select_quality("360p")
        assert tab.quality_combo.currentData() == "360p"


class TestInfoLookups:
    def test_video_info_starts_a_worker_and_locks_the_button(self, tab):
        with patch.object(dt_module, "VideoInfoWorker") as worker_class:
            tab._fetch_video_info(VIDEO)
        worker_class.assert_called_once_with(VIDEO, parent=tab)
        worker = worker_class.return_value
        worker.start.assert_called_once_with()
        worker.info_fetched.connect.assert_called_once_with(tab._on_info_fetched)
        worker.fetch_failed.connect.assert_called_once_with(tab._on_info_fetch_failed)
        assert not tab.show_info_button.isEnabled()
        assert tab.show_info_button.text() == tr("button_fetching")

    def test_playlist_info_starts_a_worker_and_locks_the_button(self, tab):
        with patch.object(dt_module, "PlaylistWorker") as worker_class:
            tab._fetch_playlist_info(PLAYLIST, "youtube")
        worker_class.assert_called_once_with(PLAYLIST, parent=tab)
        worker = worker_class.return_value
        worker.start.assert_called_once_with()
        worker.playlist_fetched.connect.assert_called_once_with(tab._on_playlist_fetched)
        worker.fetch_failed.connect.assert_called_once_with(tab._on_playlist_fetch_failed)
        assert not tab.show_info_button.isEnabled()
        assert tab.show_info_button.text() == tr("button_fetching_playlist")

    def test_info_button_ignores_a_click_while_a_fetch_runs(self, tab):
        tab.info_worker = MagicMock()
        tab.info_worker.isRunning.return_value = True
        tab.url_input.setText(VIDEO)
        with patch.object(tab, "_fetch_video_info") as fetch:
            tab._on_show_info_clicked()
        fetch.assert_not_called()

    def test_a_running_playlist_fetch_also_blocks(self, tab):
        tab.playlist_worker = MagicMock()
        tab.playlist_worker.isRunning.return_value = True
        assert tab._fetch_in_progress() is True

    def test_no_running_fetch(self, tab):
        assert tab._fetch_in_progress() is False
        assert tab.running_threads() == 0

    def test_running_threads_counts_all_three(self, tab):
        for name in ("info_worker", "playlist_worker", "subtitle_list_worker"):
            worker = MagicMock()
            worker.isRunning.return_value = True
            setattr(tab, name, worker)
        assert tab.running_threads() == 3
        tab.playlist_worker.isRunning.return_value = False
        assert tab.running_threads() == 2

    def test_second_playlist_download_does_not_fetch_twice(self, tab, queue_manager):
        tab.playlist_worker = MagicMock()
        tab.playlist_worker.isRunning.return_value = True
        tab.url_input.setText(PLAYLIST)
        with patch.object(tab, "_ask_playlist_choice") as ask, patch.object(tab, "_fetch_playlist_info") as fetch:
            assert tab.submit(start_now=True) is None
        ask.assert_not_called()
        fetch.assert_not_called()
        assert queue_manager.get_all_tasks() == []


class TestFolderButton:
    def test_open_folder_in_file_manager(self, tab):
        with patch.object(dt_module, "open_local_path", return_value=True) as opener:
            tab._open_directory()
        opener.assert_called_once_with(tab.output_input.text().strip())

    def test_open_folder_failure_is_reported(self, tab):
        with (
            patch.object(dt_module, "open_local_path", return_value=False),
            patch.object(dt_module.QMessageBox, "critical") as critical,
        ):
            tab._open_directory()
        critical.assert_called_once()
        assert critical.call_args.args[2] == tr("msg_failed_open_dir")

    def test_browse_sets_and_saves_the_folder(self, qtbot, tab, config_manager, tmp_path):
        chosen = tmp_path / "picked"
        chosen.mkdir()
        with (
            patch.object(dt_module.QFileDialog, "getExistingDirectory", return_value=str(chosen)),
            qtbot.waitSignal(tab.output_directory_saved) as saved,
        ):
            tab._browse_directory()
        assert saved.args == [str(chosen)]
        assert tab.output_input.text() == str(chosen)
        assert config_manager.get_config().output_directory == str(chosen)

    def test_cancelled_browse_changes_nothing(self, qtbot, tab, config_manager):
        before = tab.output_input.text()
        with (
            patch.object(dt_module.QFileDialog, "getExistingDirectory", return_value=""),
            qtbot.assertNotEmitted(tab.output_directory_saved),
        ):
            tab._browse_directory()
        assert tab.output_input.text() == before
