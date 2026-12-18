"""
Tests for the three background look-up workers (video info, playlist info,
subtitle list).

``run()`` is called directly, so no thread starts and the signals arrive at
once. yt-dlp is never reached: the wrapper and the playlist fetcher are
replaced with mocks.
"""

from unittest.mock import MagicMock

import pytest

import src.backend.playlist_worker as pw_module
import src.backend.subtitle_list_worker as sw_module
import src.backend.video_info_worker as vw_module
from src.backend.playlist_fetcher import PlaylistInfo
from src.backend.playlist_worker import PlaylistWorker
from src.backend.subtitle_list_worker import SubtitleListWorker
from src.backend.video_info_worker import VideoInfoWorker
from src.models.video_info import VideoInfo

URL = "https://www.youtube.com.example.net/watch?v=aaaaaaaaaaa"


def _collect(signal):
    seen = []
    signal.connect(seen.append)
    return seen


def _wrapper_returning(monkeypatch, module, **methods):
    wrapper = MagicMock(**methods)
    monkeypatch.setattr(module, "YtDlpWrapper", lambda: wrapper)
    return wrapper


class TestVideoInfoWorker:
    def test_success_emits_the_info(self, qtbot, monkeypatch):
        info = VideoInfo(title="Sample", url=URL)
        wrapper = _wrapper_returning(monkeypatch, vw_module, get_video_info=MagicMock(return_value=info))
        worker = VideoInfoWorker(URL)
        fetched, failed = _collect(worker.info_fetched), _collect(worker.fetch_failed)
        worker.run()
        assert fetched == [info]
        assert failed == []
        wrapper.get_video_info.assert_called_once_with(URL)

    def test_nothing_found_emits_a_failure(self, qtbot, monkeypatch):
        _wrapper_returning(monkeypatch, vw_module, get_video_info=MagicMock(return_value=None))
        worker = VideoInfoWorker(URL)
        fetched, failed = _collect(worker.info_fetched), _collect(worker.fetch_failed)
        worker.run()
        assert fetched == []
        assert len(failed) == 1
        assert "Could not extract video information" in failed[0]

    def test_exception_emits_a_failure_with_the_reason(self, qtbot, monkeypatch):
        _wrapper_returning(monkeypatch, vw_module, get_video_info=MagicMock(side_effect=RuntimeError("boom")))
        worker = VideoInfoWorker(URL)
        failed = _collect(worker.fetch_failed)
        worker.run()
        assert failed == ["Error fetching video info: boom"]

    def test_keeps_its_url(self):
        assert VideoInfoWorker(URL).url == URL


class TestPlaylistWorker:
    def test_success_emits_the_playlist(self, qtbot, monkeypatch):
        playlist = PlaylistInfo(title="List", url=URL, video_count=0)
        fetch = MagicMock(return_value=playlist)
        monkeypatch.setattr(pw_module.PlaylistFetcher, "fetch_playlist_info", fetch)
        worker = PlaylistWorker(URL)
        fetched, failed = _collect(worker.playlist_fetched), _collect(worker.fetch_failed)
        worker.run()
        assert fetched == [playlist]
        assert failed == []
        fetch.assert_called_once_with(URL)

    def test_nothing_found_emits_a_failure(self, qtbot, monkeypatch):
        monkeypatch.setattr(pw_module.PlaylistFetcher, "fetch_playlist_info", MagicMock(return_value=None))
        worker = PlaylistWorker(URL)
        fetched, failed = _collect(worker.playlist_fetched), _collect(worker.fetch_failed)
        worker.run()
        assert fetched == []
        assert len(failed) == 1
        assert "Could not extract playlist information" in failed[0]

    def test_exception_emits_a_failure_with_the_reason(self, qtbot, monkeypatch):
        monkeypatch.setattr(pw_module.PlaylistFetcher, "fetch_playlist_info", MagicMock(side_effect=ValueError("bad")))
        worker = PlaylistWorker(URL)
        failed = _collect(worker.fetch_failed)
        worker.run()
        assert failed == ["Error fetching playlist info: bad"]


class TestSubtitleListWorker:
    def test_success_emits_the_languages(self, qtbot, monkeypatch):
        subs = {"en": {"name": "English", "auto": False}, "de": {"name": "German", "auto": True}}
        wrapper = _wrapper_returning(monkeypatch, sw_module, get_available_subtitles=MagicMock(return_value=subs))
        worker = SubtitleListWorker(URL)
        fetched, failed = _collect(worker.subtitles_fetched), _collect(worker.fetch_failed)
        worker.run()
        assert fetched == [subs]
        assert failed == []
        wrapper.get_available_subtitles.assert_called_once_with(URL)

    @pytest.mark.parametrize("empty", [None, {}])
    def test_no_subtitles_is_an_empty_result_not_a_failure(self, qtbot, monkeypatch, empty):
        _wrapper_returning(monkeypatch, sw_module, get_available_subtitles=MagicMock(return_value=empty))
        worker = SubtitleListWorker(URL)
        fetched, failed = _collect(worker.subtitles_fetched), _collect(worker.fetch_failed)
        worker.run()
        assert fetched == [{}]
        assert failed == []

    def test_exception_emits_a_failure_with_the_reason(self, qtbot, monkeypatch):
        _wrapper_returning(monkeypatch, sw_module, get_available_subtitles=MagicMock(side_effect=OSError("down")))
        worker = SubtitleListWorker(URL)
        failed = _collect(worker.fetch_failed)
        worker.run()
        assert failed == ["Error fetching subtitles: down"]
