"""
Tests for the audio bitrate and the maximum frame rate (1.3.0).

All offline: they check the yt-dlp options that the app builds, the preset
checks, and the Download tab controls. Nothing downloads.
"""

import json
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QMainWindow

from src.backend.config_manager import ConfigManager
from src.backend.download_options import (
    DownloadOptions,
    build_postprocessors,
    build_ydl_opts,
    cap_format_fps,
    valid_max_fps,
)
from src.backend.download_preferences import DownloadPreferences
from src.backend.download_presets import DownloadPreset, export_data, parse_presets_file_text, preset_from_dict
from src.backend.download_worker import download_options_for
from src.backend.format_handler import FormatHandler
from src.backend.queue_manager import QueueManager
from src.backend.yt_dlp_wrapper import YoutubeDL, YtDlpWrapper
from src.models.download_task import DownloadTask
from src.ui.download_tab import DownloadTab
from src.utils.translations import get_translation_manager, tr

OUT = "downloads"
URL = "https://example.com/v"


def _options(quality="Best Quality", **kwargs):
    return DownloadOptions(URL, OUT, FormatHandler.get_format_string(quality), **kwargs)


def _choose(fmt, formats):
    """The format ids yt-dlp picks for ``fmt`` from ``formats`` (no network)."""
    with YoutubeDL({"quiet": True, "simulate": True}) as ydl:
        selector = ydl.build_format_selector(fmt)
        chosen = list(selector({"formats": formats, "incomplete_formats": False}))
    return {f["format_id"] for f in chosen[0]["requested_formats"]}


def _video(format_id, fps=None, height=1080):
    data = {"format_id": format_id, "ext": "mp4", "vcodec": "avc1", "acodec": "none", "height": height, "url": "u"}
    if fps is not None:
        data["fps"] = fps
    return data


AUDIO = {"format_id": "a", "ext": "m4a", "vcodec": "none", "acodec": "aac", "url": "u"}


# ---------- format string ----------


def test_default_format_string_is_unchanged():
    assert build_ydl_opts(_options())["format"] == "bestvideo+bestaudio/best"


def test_best_quality_with_fps_cap():
    fmt = build_ydl_opts(_options(max_fps=30))["format"]
    assert fmt == "bestvideo[fps<=?30]+bestaudio/best[fps<=?30]/bestvideo+bestaudio/best"


def test_height_capped_quality_with_fps_cap():
    original = FormatHandler.get_format_string("720p (HD)")
    fmt = build_ydl_opts(_options("720p (HD)", max_fps=60))["format"]
    # The original string stays whole as the fallback at the end.
    assert fmt.endswith("/" + original)
    assert fmt.startswith("bestvideo[fps<=?60][height<=?720]+bestaudio/best[fps<=?60][height<=?720]")
    assert "bestaudio[fps" not in fmt


@pytest.mark.parametrize("quality", ["Best Quality", "1080p (Full HD)", "360p"])
@pytest.mark.parametrize("fps", [30, 60])
def test_capped_strings_parse_in_yt_dlp(quality, fps):
    fmt = build_ydl_opts(_options(quality, max_fps=fps))["format"]
    assert YtDlpWrapper.format_selector_error(fmt) is None


def test_any_frame_rate_changes_nothing():
    assert cap_format_fps("bestvideo+bestaudio/best", 0) == "bestvideo+bestaudio/best"


def test_custom_format_wins_over_fps():
    options = _options(max_fps=30, custom_format="bestvideo[height<=480]+bestaudio")
    assert build_ydl_opts(options)["format"] == "bestvideo[height<=480]+bestaudio"


def test_audio_only_ignores_fps():
    assert build_ydl_opts(_options(audio_only=True, max_fps=30))["format"] == "bestaudio"


@pytest.mark.parametrize("value", [0, 30, 60])
def test_valid_max_fps_keeps_known_values(value):
    assert valid_max_fps(value) == value


@pytest.mark.parametrize("value", [-1, 24, 120, True, "30", None, 30.0])
def test_valid_max_fps_rejects_the_rest(value):
    assert valid_max_fps(value) == 0


def test_selector_still_downloads_when_no_format_fits():
    """Only 60 fps video and a 30 fps cap: the original choice still matches."""
    fmt = build_ydl_opts(_options(max_fps=30))["format"]
    assert _choose(fmt, [_video("v", fps=60), AUDIO]) == {"v", "a"}


def test_selector_prefers_a_format_under_the_cap():
    fmt = build_ydl_opts(_options(max_fps=30))["format"]
    formats = [_video("v60", fps=60), _video("v30", fps=30, height=720), AUDIO]
    assert _choose(fmt, formats) == {"v30", "a"}


def test_selector_accepts_a_format_without_fps_data():
    fmt = build_ydl_opts(_options(max_fps=30))["format"]
    assert _choose(fmt, [_video("vn"), AUDIO]) == {"vn", "a"}


# ---------- audio bitrate ----------


@pytest.mark.parametrize(
    ("quality", "bitrate"),
    [("Best Quality", "0"), ("Audio 320kbps", "320"), ("Audio 192kbps", "192"), ("Audio 128kbps", "128")],
)
@pytest.mark.parametrize("audio_format", ["mp3", "m4a", "opus", "vorbis"])
def test_lossy_audio_uses_preferredquality(quality, bitrate, audio_format):
    task = DownloadTask(URL, OUT, quality, audio_only=True, audio_format=audio_format)
    options = download_options_for(task, DownloadPreferences())
    extract = build_postprocessors(options)[0]
    assert extract["key"] == "FFmpegExtractAudio"
    assert extract["preferredcodec"] == audio_format
    assert extract["preferredquality"] == bitrate


def test_download_options_for_passes_the_fps_cap():
    task = DownloadTask(URL, OUT, "Best Quality", max_fps=30)
    assert download_options_for(task, DownloadPreferences()).max_fps == 30
    audio = DownloadTask(URL, OUT, "Best Quality", audio_only=True, max_fps=30)
    assert download_options_for(audio, DownloadPreferences()).max_fps == 0
    bad = DownloadTask(URL, OUT, "Best Quality", max_fps=24)
    assert download_options_for(bad, DownloadPreferences()).max_fps == 0


def test_task_keeps_the_fps_cap_in_the_queue_file():
    task = DownloadTask(URL, OUT, "Best Quality", max_fps=60)
    assert DownloadTask.from_dict(task.to_dict()).max_fps == 60
    data = task.to_dict()
    del data["max_fps"]
    assert DownloadTask.from_dict(data).max_fps == 0


# ---------- presets ----------


def test_preset_defaults_to_any_frame_rate():
    assert DownloadPreset(name="P").max_fps == 0


@pytest.mark.parametrize("value", [30, 60, 0])
def test_preset_accepts_known_frame_rates(value):
    preset, adjusted = preset_from_dict({"name": "P", "max_fps": value})
    assert preset.max_fps == value
    assert not adjusted


@pytest.mark.parametrize("value", [24, -5, True, "30", 30.5, None])
def test_preset_replaces_a_bad_frame_rate(value):
    preset, adjusted = preset_from_dict({"name": "P", "max_fps": value})
    assert preset.max_fps == 0
    assert adjusted


def test_old_preset_without_the_option_loads():
    preset, adjusted = preset_from_dict({"name": "P", "quality": "720p (HD)"})
    assert preset.max_fps == 0
    assert not adjusted


def test_export_and_import_keep_the_frame_rate():
    text = json.dumps(export_data([DownloadPreset(name="P", max_fps=60)]))
    assert parse_presets_file_text(text).presets[0].max_fps == 60


# ---------- Download tab ----------


@pytest.fixture(autouse=True)
def english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


@pytest.fixture
def tab(qtbot, tmp_path):
    out = tmp_path / "downloads"
    out.mkdir()
    manager = ConfigManager(config_path=tmp_path / "config.json")
    manager.load_config()
    manager.update_config(output_directory=str(out), last_url="")
    with patch.object(DownloadTab, "_auto_detect_clipboard_url"):
        tab = DownloadTab(manager, QueueManager(max_concurrent=1))
    win = QMainWindow()
    win.setCentralWidget(tab)
    qtbot.addWidget(win)
    tab.test_window = win
    return tab


def test_fps_combo_defaults_to_any_and_has_three_choices(tab):
    assert tab.max_fps_combo.count() == 3
    assert tab._current_max_fps() == 0
    assert tab.max_fps_combo.itemText(0) == "Any"
    assert tab.max_fps_combo.itemText(1) == "60 fps"


def test_fps_combo_goes_into_task_and_preset(tab):
    tab.max_fps_combo.setCurrentIndex(tab.max_fps_combo.findData(30))
    assert tab._build_task(URL, "downloads").max_fps == 30
    preset = tab.capture_preset("P")
    assert preset.max_fps == 30
    tab.max_fps_combo.setCurrentIndex(0)
    tab.apply_preset(preset)
    assert tab._current_max_fps() == 30


def test_audio_task_has_no_fps_cap(tab):
    tab.max_fps_combo.setCurrentIndex(tab.max_fps_combo.findData(60))
    tab.download_type_combo.setCurrentIndex(tab.download_type_combo.findData("audio"))
    assert tab._build_task(URL, "downloads").max_fps == 0
    assert tab.max_fps_combo.isHidden()


def test_quality_list_is_off_for_lossless_audio(tab):
    tab.download_type_combo.setCurrentIndex(tab.download_type_combo.findData("audio"))
    assert tab.quality_combo.isEnabled()
    for key, enabled in (("FLAC (Lossless)", False), ("WAV (Uncompressed)", False), ("Vorbis/OGG", True)):
        tab.audio_format_combo.setCurrentIndex(tab.audio_format_combo.findData(key))
        assert tab.quality_combo.isEnabled() is enabled
    tab.audio_format_combo.setCurrentIndex(tab.audio_format_combo.findData("FLAC (Lossless)"))
    assert tab.quality_combo.toolTip() == tr("tooltip_audio_bitrate_lossless")
    tab.download_type_combo.setCurrentIndex(tab.download_type_combo.findData("video"))
    assert tab.quality_combo.isEnabled()
