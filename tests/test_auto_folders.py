"""Tests for the automatic folders (1.2.0): by site, channel or date.

The download is faked, but the folder and file names come from the real
vendored YoutubeDL: the fake replaces only ``extract_info`` (no network) and
``process_video_result`` (no format selection, no real download). yt-dlp's
own ``process_ie_result`` still runs, so the wrapper's folder hook and the
playlist handling of yt-dlp are tested as they run in the app.
"""

from __future__ import annotations

import json
import os
import time

import pytest

from src.backend import yt_dlp_wrapper as mod
from src.backend.config_manager import ConfigManager
from src.backend.download_options import (
    AUTO_FOLDER_CHANNEL,
    AUTO_FOLDER_DATE,
    AUTO_FOLDER_FALLBACK,
    AUTO_FOLDER_FIELD,
    AUTO_FOLDER_MAX_LENGTH,
    AUTO_FOLDER_MODES,
    AUTO_FOLDER_OFF,
    AUTO_FOLDER_SITE,
    FILENAME_PRESET_CUSTOM,
    FILENAME_PRESET_UPLOADER_TITLE,
    VIDEO_FILENAME_TEMPLATE,
    DownloadOptions,
    build_ydl_opts,
    safe_folder_name,
)
from src.backend.download_preferences import DownloadPreferences
from src.backend.download_worker import download_options_for
from src.models.app_config import AppConfig
from src.models.download_task import DownloadTask
from src.utils.translations import TRANSLATIONS

URL = "https://youtube.com.example.net/watch?v=madeup0001"


def _video(**fields):
    info = {
        "id": "madeup0001",
        "title": "Sample clip",
        "ext": "mp4",
        "height": 720,
        "extractor": "youtube",
        "extractor_key": "Youtube",
        "webpage_url": URL,
        "channel": "Sample Channel",
        "upload_date": "20240315",
    }
    info.update(fields)
    return {key: value for key, value in info.items() if value is not None}


def _post(entries, **fields):
    post = {
        "_type": "playlist",
        "id": "post0001",
        "title": "Sample post",
        "extractor": "instagram",
        "extractor_key": "Instagram",
        "webpage_url": "https://other.example/p/post0001",
        "entries": entries,
    }
    post.update(fields)
    return {key: value for key, value in post.items() if value is not None}


class _FakeYDL(mod.YoutubeDL):
    """Real YoutubeDL that "extracts" ``fake_info`` and writes a small file per video."""

    fake_info: dict = {}

    def extract_info(self, url, download=True, **kwargs):
        return self.process_ie_result(json.loads(json.dumps(type(self).fake_info)), download)

    def process_video_result(self, info_dict, download=True):
        info, _ = self.pre_process(info_dict, "video")
        path = self.prepare_filename(info)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as f:
                f.write("new")
        return {**info, "requested_downloads": [{"filepath": path}]}


@pytest.fixture(autouse=True)
def _fake_ytdlp(monkeypatch):
    monkeypatch.setattr(mod, "YoutubeDL", _FakeYDL)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_ffmpeg_location", lambda self: None)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_deno_location", lambda self: None)
    yield
    assert not mod._reserved_outputs, "a download left a reservation behind"


def _download(tmp_path, info, mode, **kwargs):
    _FakeYDL.fake_info = info
    params = {
        "url": URL,
        "output_dir": str(tmp_path),
        "format_string": "best",
        "download_thumbnail": False,
        "auto_folder": mode,
    }
    params.update(kwargs)
    wrapper = mod.YtDlpWrapper()
    ok = wrapper.download(DownloadOptions(**params))
    assert ok is True, wrapper.last_error
    return wrapper.last_output_files


def _relative(tmp_path, paths):
    return [os.path.relpath(path, tmp_path).replace(os.sep, "/") for path in paths]


# ---------- the output template ----------


def _opts(**kwargs):
    return DownloadOptions(URL, os.path.join("downloads", "here"), "best", **kwargs)


def test_off_is_the_default_and_keeps_the_old_template():
    opts = _opts()
    assert opts.auto_folder == AUTO_FOLDER_OFF
    assert opts.uses_auto_folder is False
    assert opts.output_template == os.path.join("downloads", "here", VIDEO_FILENAME_TEMPLATE)
    assert build_ydl_opts(opts)["outtmpl"] == opts.output_template


@pytest.mark.parametrize("mode", [AUTO_FOLDER_SITE, AUTO_FOLDER_CHANNEL, AUTO_FOLDER_DATE])
def test_a_mode_puts_the_folder_field_before_the_file_name(mode):
    opts = _opts(auto_folder=mode)
    assert opts.output_template == os.path.join("downloads", "here", AUTO_FOLDER_FIELD, VIDEO_FILENAME_TEMPLATE)
    assert opts.image_output_template.startswith(os.path.join("downloads", "here", AUTO_FOLDER_FIELD) + os.sep)


@pytest.mark.parametrize(
    ("preset", "custom", "name"),
    [
        (FILENAME_PRESET_UPLOADER_TITLE, "", "%(uploader)s - %(title).150s.%(ext)s"),
        (FILENAME_PRESET_CUSTOM, "%(id)s.%(ext)s", "%(id)s.%(ext)s"),
    ],
)
def test_file_name_presets_still_apply(preset, custom, name):
    opts = _opts(auto_folder=AUTO_FOLDER_SITE, filename_preset=preset, custom_filename_template=custom)
    assert opts.output_template == os.path.join("downloads", "here", AUTO_FOLDER_FIELD, name)


def test_unknown_mode_is_off():
    assert _opts(auto_folder="bogus").output_template == _opts().output_template


# ---------- folder names ----------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Sample Channel", "Sample Channel"),
        ("  Padded  ", "Padded"),
        ("", AUTO_FOLDER_FALLBACK),
        ("   ", AUTO_FOLDER_FALLBACK),
        (".", AUTO_FOLDER_FALLBACK),
        ("..", AUTO_FOLDER_FALLBACK),
        ("....", AUTO_FOLDER_FALLBACK),
        (". .", AUTO_FOLDER_FALLBACK),
        ("a/b", AUTO_FOLDER_FALLBACK),
        ("a\\b", AUTO_FOLDER_FALLBACK),
        (None, AUTO_FOLDER_FALLBACK),
        (42, AUTO_FOLDER_FALLBACK),
    ],
)
def test_safe_folder_name(value, expected):
    assert safe_folder_name(value) == expected


def test_long_folder_name_is_cut():
    assert safe_folder_name("x" * 300) == "x" * AUTO_FOLDER_MAX_LENGTH


@pytest.fixture
def ydl():
    return mod.YoutubeDL({"quiet": True, "windowsfilenames": True})


def test_folder_name_by_site(ydl):
    assert mod.auto_folder_name(ydl, _video(), AUTO_FOLDER_SITE) == "Youtube"
    assert mod.auto_folder_name(ydl, _video(extractor_key=None), AUTO_FOLDER_SITE) is None


def test_folder_name_by_channel_falls_back_to_uploader(ydl):
    assert mod.auto_folder_name(ydl, _video(), AUTO_FOLDER_CHANNEL) == "Sample Channel"
    info = _video(channel=None, uploader="Sample Uploader")
    assert mod.auto_folder_name(ydl, info, AUTO_FOLDER_CHANNEL) == "Sample Uploader"
    info = _video(channel="", uploader=None, uploader_id="sample_id")
    assert mod.auto_folder_name(ydl, info, AUTO_FOLDER_CHANNEL) == "sample_id"
    assert mod.auto_folder_name(ydl, _video(channel=None), AUTO_FOLDER_CHANNEL) is None


@pytest.mark.parametrize("name", ["..", ".", "  ", "\x01..\x02"])
def test_dot_channel_names_give_no_folder(ydl, name):
    assert mod.auto_folder_name(ydl, _video(channel=name), AUTO_FOLDER_CHANNEL) is None


def test_path_in_channel_name_is_sanitized_by_ytdlp(ydl):
    name = mod.auto_folder_name(ydl, _video(channel="../../etc"), AUTO_FOLDER_CHANNEL)
    assert name and "/" not in name and "\\" not in name


def test_folder_name_by_date(ydl):
    assert mod.auto_folder_name(ydl, _video(), AUTO_FOLDER_DATE) == "2024-03"
    info = _video(upload_date=None, release_date="20231105")
    assert mod.auto_folder_name(ydl, info, AUTO_FOLDER_DATE) == "2023-11"


def test_folder_name_without_date_is_the_download_month(ydl):
    info = _video(upload_date=None)
    assert mod.auto_folder_name(ydl, info, AUTO_FOLDER_DATE) == time.strftime("%Y-%m")
    assert mod.auto_folder_name(ydl, info, AUTO_FOLDER_DATE, download_date=False) is None


# ---------- downloads ----------


def test_off_saves_in_the_download_folder(tmp_path):
    assert _relative(tmp_path, _download(tmp_path, _video(), AUTO_FOLDER_OFF)) == ["Sample clip_720p.mp4"]


@pytest.mark.parametrize(
    ("mode", "folder"),
    [(AUTO_FOLDER_SITE, "Youtube"), (AUTO_FOLDER_CHANNEL, "Sample Channel"), (AUTO_FOLDER_DATE, "2024-03")],
)
def test_download_goes_into_the_subfolder(tmp_path, mode, folder):
    paths = _download(tmp_path, _video(), mode)
    assert _relative(tmp_path, paths) == [f"{folder}/Sample clip_720p.mp4"]
    assert os.path.isfile(paths[0])


@pytest.mark.parametrize("channel", ["..", "../..", "../../outside"])
def test_channel_name_cannot_leave_the_download_folder(tmp_path, channel):
    out = tmp_path / "downloads"
    out.mkdir()
    (path,) = _download(out, _video(channel=channel), AUTO_FOLDER_CHANNEL)
    real_out = os.path.realpath(out)
    assert os.path.commonpath([os.path.realpath(path), real_out]) == real_out
    assert sorted(p.name for p in tmp_path.iterdir()) == ["downloads"]


def test_missing_channel_goes_to_unknown(tmp_path):
    paths = _download(tmp_path, _video(channel=None), AUTO_FOLDER_CHANNEL)
    assert _relative(tmp_path, paths) == [f"{AUTO_FOLDER_FALLBACK}/Sample clip_720p.mp4"]


def test_duplicate_numbering_checks_the_subfolder(tmp_path):
    first = _download(tmp_path, _video(), AUTO_FOLDER_SITE)
    second = _download(tmp_path, _video(), AUTO_FOLDER_SITE)
    assert _relative(tmp_path, first) == ["Youtube/Sample clip_720p.mp4"]
    assert _relative(tmp_path, second) == ["Youtube/Sample clip_720p (1).mp4"]


def test_same_name_in_another_folder_is_not_numbered(tmp_path):
    (tmp_path / "Sample clip_720p.mp4").write_text("old")
    paths = _download(tmp_path, _video(), AUTO_FOLDER_SITE)
    assert _relative(tmp_path, paths) == ["Youtube/Sample clip_720p.mp4"]


def test_post_items_stay_in_the_folder_of_the_post(tmp_path):
    entries = [
        _video(id="item1", title="One", channel="Item Channel", extractor_key="Instagram"),
        _video(id="item2", title="Two", channel="Other Channel", extractor_key="Instagram"),
    ]
    paths = _download(tmp_path, _post(entries, channel="Post Channel"), AUTO_FOLDER_CHANNEL)
    assert _relative(tmp_path, paths) == ["Post Channel/One_720p.mp4", "Post Channel/Two_720p.mp4"]


def test_post_without_its_own_value_lets_each_item_decide(tmp_path):
    entries = [
        _video(id="item1", title="One", upload_date="20240101"),
        _video(id="item2", title="Two", upload_date="20240202"),
    ]
    paths = _download(tmp_path, _post(entries), AUTO_FOLDER_DATE)
    assert _relative(tmp_path, paths) == ["2024-01/One_720p.mp4", "2024-02/Two_720p.mp4"]


def test_post_json_follows_the_folder_of_the_post(tmp_path):
    """The JSON of a whole post uses the same field, so the side-file code finds it."""
    _FakeYDL.fake_info = _post([_video(id="item1", title="One")], channel="Post Channel")
    options = DownloadOptions(URL, str(tmp_path), "best", download_thumbnail=False, auto_folder=AUTO_FOLDER_CHANNEL)
    ydl = mod.YoutubeDL(build_ydl_opts(options))
    reserved: list[str] = []
    mod._configure_ydl(ydl, options, reserved)
    try:
        info = ydl.extract_info(URL)
        path = mod._post_json_path(ydl, info)
    finally:
        mod._release_outputs(reserved)
    assert _relative(tmp_path, [path]) == ["Post Channel/Sample post.info.json"]


# ---------- settings ----------


def test_preferences_keep_a_valid_mode():
    for mode in AUTO_FOLDER_MODES:
        config = AppConfig(output_directory="/tmp", auto_folder=mode)
        prefs = DownloadPreferences.from_config(config)
        assert prefs.auto_folder == mode
        assert prefs.rejected == ()


def test_preferences_replace_an_unknown_mode():
    prefs = DownloadPreferences.from_config(AppConfig(output_directory="/tmp", auto_folder="../x"))
    assert prefs.auto_folder == AUTO_FOLDER_OFF
    assert prefs.rejected == ("auto_folder",)


def test_old_config_file_loads_with_folders_off(tmp_path):
    data = AppConfig(output_directory=str(tmp_path)).to_dict()
    del data["auto_folder"]
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    config = ConfigManager(config_path=path).load_config()
    assert config.auto_folder == AUTO_FOLDER_OFF
    assert DownloadPreferences.from_config(config) == DownloadPreferences()


def test_setting_is_saved_and_loaded(tmp_path):
    path = tmp_path / "config.json"
    manager = ConfigManager(config_path=path)
    manager.load_config()
    manager.update_config(output_directory=str(tmp_path), auto_folder=AUTO_FOLDER_DATE)
    assert ConfigManager(config_path=path).load_config().auto_folder == AUTO_FOLDER_DATE


def test_worker_passes_the_mode_to_the_download(tmp_path):
    task = DownloadTask(url=URL, output_directory=str(tmp_path), quality="Best Quality")
    options = download_options_for(task, DownloadPreferences(auto_folder=AUTO_FOLDER_CHANNEL))
    assert options.auto_folder == AUTO_FOLDER_CHANNEL


def test_settings_control_loads_and_saves_the_mode(qtbot):
    from src.ui.advanced_download_options import AdvancedDownloadOptions

    widget = AdvancedDownloadOptions()
    qtbot.addWidget(widget)
    assert widget.auto_folder_combo.count() == len(AUTO_FOLDER_MODES)
    widget.load(AppConfig(output_directory="/tmp", auto_folder=AUTO_FOLDER_SITE))
    assert widget.config_values()["auto_folder"] == AUTO_FOLDER_SITE
    widget.load(AppConfig(output_directory="/tmp", auto_folder="bogus"))
    assert widget.config_values()["auto_folder"] == AUTO_FOLDER_OFF


def test_texts_exist_in_english_and_hebrew():
    keys = ["label_auto_folder", "tooltip_auto_folder"] + [f"auto_folder_{mode}" for mode in AUTO_FOLDER_MODES]
    for lang in ("en", "he"):
        for key in keys:
            assert TRANSLATIONS[lang].get(key), f"{lang} misses {key}"
    assert all(TRANSLATIONS["en"][key] != TRANSLATIONS["he"][key] for key in keys)
