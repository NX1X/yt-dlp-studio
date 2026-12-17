"""Playlist entries with missing values, and the file name length cap.

A YouTube playlist can hold a deleted, private or upcoming video. yt-dlp then
sends keys such as "duration" with the value None, and the playlist dialog
crashed on ``None > 0`` (crash reports of 2026-12-12, app 1.0.0).
"""

import pytest

import src.backend.playlist_fetcher as playlist_mod
from src.backend.download_options import (
    MAX_FILE_NAME_CHARS,
    TITLE_MAX_CHARS,
    VIDEO_FILENAME_TEMPLATE,
    DownloadOptions,
    build_ydl_opts,
)
from src.backend.playlist_fetcher import PlaylistVideoInfo
from src.utils.translations import tr

PLAYLIST = "https://www.youtube.com/playlist?list=PL1"


class _FakeYDL:
    info: dict = {}

    def __init__(self, params):
        self.params = params

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False, **kwargs):
        return self.info


@pytest.fixture
def fake_playlist(monkeypatch):
    monkeypatch.setattr(playlist_mod, "YoutubeDL", _FakeYDL)
    return _FakeYDL


def _entry_with_nones():
    return {
        "title": None,
        "url": None,
        "webpage_url": "https://www.youtube.com/watch?v=gone",
        "duration": None,
        "thumbnail": None,
        "uploader": None,
        "channel": None,
        "view_count": None,
    }


def test_entry_with_none_values_gets_safe_defaults(fake_playlist):
    fake_playlist.info = {
        "_type": "playlist",
        "title": "PL",
        "entries": [_entry_with_nones(), {"title": "Ok", "url": "https://y/1", "duration": 61.0}],
    }
    info = playlist_mod.PlaylistFetcher.fetch_playlist_info(PLAYLIST)
    gone, ok = info.videos
    assert gone.duration == 0
    assert gone.title == tr("text_unknown_title")
    assert gone.url == "https://www.youtube.com/watch?v=gone"
    assert gone.uploader == ""
    assert gone.view_count == 0
    assert ok.duration == 61.0


@pytest.mark.parametrize("duration", [None, 0, -1])
def test_duration_text_for_a_missing_duration(duration):
    video = PlaylistVideoInfo(title="t", url="u", duration=duration)
    assert video.get_duration_formatted() == "Unknown"


def test_playlist_dialog_opens_with_a_missing_duration(qtbot, fake_playlist):
    from src.ui.playlist_dialog import PlaylistDialog

    fake_playlist.info = {"_type": "playlist", "title": "PL", "entries": [_entry_with_nones()]}
    info = playlist_mod.PlaylistFetcher.fetch_playlist_info(PLAYLIST)
    dialog = PlaylistDialog(info)
    qtbot.addWidget(dialog)
    assert dialog.videos_table.rowCount() == 1


def test_file_names_are_capped(tmp_path):
    opts = build_ydl_opts(DownloadOptions("https://www.youtube.com/watch?v=x", str(tmp_path), "best"))
    assert opts["trim_file_name"] == MAX_FILE_NAME_CHARS == 240
    assert f"%(title).{TITLE_MAX_CHARS}s" in VIDEO_FILENAME_TEMPLATE


def test_a_long_title_keeps_the_id_and_the_extension(tmp_path):
    import yt_dlp

    from src.backend.download_options import IMAGE_FILENAME_TEMPLATE

    # The name alone, without a folder: on Windows yt-dlp also keeps the whole
    # path under about 260 characters, and a long test folder (the runner's
    # temp path) would cut the name further. A Downloads folder leaves room.
    opts = {"outtmpl": IMAGE_FILENAME_TEMPLATE, "trim_file_name": MAX_FILE_NAME_CHARS}
    info = {"title": "x" * 600, "id": "894001431010656256", "ext": "jpg"}
    with yt_dlp.YoutubeDL(opts) as ydl:
        name = ydl.prepare_filename(info)
    assert name == "x" * 150 + " [894001431010656256].jpg"


@pytest.mark.parametrize(("duration", "text"), [(37.5, "00:37"), (3725.9, "01:02:05"), (61, "01:01")])
def test_video_info_duration_accepts_a_float(duration, text):
    # X and Facebook give a float duration; the Info dialog crashed on it
    # (crash reports of 2026-12-17, app 1.1.0 test build).
    from src.models.video_info import VideoInfo

    info = VideoInfo.from_yt_dlp_dict({"title": "t", "webpage_url": "https://x.example/1", "duration": duration})
    assert info.get_duration_formatted() == text


def test_info_dialog_opens_with_a_float_duration(qtbot, monkeypatch):
    from src.models.video_info import VideoInfo
    from src.ui import video_info_dialog

    monkeypatch.setattr(video_info_dialog.VideoInfoDialog, "_load_thumbnail", lambda self, *a, **k: None)
    info = VideoInfo.from_yt_dlp_dict({"title": "t", "webpage_url": "https://x.example/1", "duration": 37.5})
    dialog = video_info_dialog.VideoInfoDialog(info)
    qtbot.addWidget(dialog)
