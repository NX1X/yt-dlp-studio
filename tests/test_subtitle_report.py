"""Tests for the notice about subtitle languages a video does not have."""

from __future__ import annotations

import time

import pytest

from src.backend import yt_dlp_wrapper as mod
from src.backend.download_options import DownloadOptions
from src.backend.subtitle_report import missing_subtitle_languages, subtitle_notices
from src.utils.translations import TRANSLATIONS

from .test_download_characterization import DENO_PATH, FFMPEG_DIR, URL, _RecordingYDL, _write_output


def _info(subs=(), auto=()):
    return {
        "subtitles": {lang: [{"ext": "vtt"}] for lang in subs},
        "automatic_captions": {lang: [{"ext": "vtt"}] for lang in auto},
    }


def test_all_requested_languages_present():
    assert missing_subtitle_languages(_info(["en"], ["he"]), ["en", "he"]) == (False, [])


def test_some_languages_missing_keep_the_order_asked():
    assert missing_subtitle_languages(_info(["en"]), ["fr", "en", "de", "fr"]) == (False, ["fr", "de"])


def test_no_subtitles_at_all():
    assert missing_subtitle_languages(_info(), ["en"]) == (True, [])
    assert missing_subtitle_languages({"subtitles": {"en": []}}, ["en"]) == (True, [])


def test_not_a_dict_is_ignored():
    assert missing_subtitle_languages(None, ["en"]) == (False, [])


def test_all_and_exclusions_are_never_missing():
    assert missing_subtitle_languages(_info(["en"]), ["all", "-live_chat"]) == (False, [])


def test_pattern_matches_like_yt_dlp():
    assert missing_subtitle_languages(_info(["en-US"]), ["en.*"]) == (False, [])
    assert missing_subtitle_languages(_info(["en-US"]), ["fr.*"]) == (False, ["fr.*"])


def test_bad_pattern_is_missing_not_an_error():
    assert missing_subtitle_languages(_info(["en"]), ["(oops"]) == (False, ["(oops"])


def test_hebrew_pair_is_satisfied_by_one_code():
    assert missing_subtitle_languages(_info(["iw"]), ["he", "iw"]) == (False, [])
    assert missing_subtitle_languages(_info(["he"]), ["he", "iw"]) == (False, [])
    assert missing_subtitle_languages(_info(["en"]), ["he", "iw"]) == (False, ["he", "iw"])
    # Only "he" asked: "iw" is not an answer.
    assert missing_subtitle_languages(_info(["iw"]), ["he"]) == (False, ["he"])


def test_playlist_result_gives_one_notice_for_each_kind():
    result = {"entries": [_info(["en"]), _info(["en"]), _info(), _info(["fr"])]}
    assert subtitle_notices(result, ["fr"]) == [("missing", ["fr"]), ("none", [])]


def test_single_video_with_all_languages_gives_no_notice():
    assert subtitle_notices(_info(["en"]), ["en"]) == []


@pytest.fixture
def run(monkeypatch, tmp_path):
    _RecordingYDL.runs = []
    monkeypatch.setattr(mod, "YoutubeDL", _RecordingYDL)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_ffmpeg_location", lambda self: FFMPEG_DIR)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_deno_location", lambda self: DENO_PATH)
    monkeypatch.setattr(time, "sleep", lambda s: None)

    def go(info, **kwargs):
        _RecordingYDL.extract = staticmethod(lambda ydl, url: _write_output(ydl, info=info))
        messages: list[str] = []
        wrapper = mod.YtDlpWrapper(log_callback=messages.append)
        options = DownloadOptions(
            url=URL, output_dir=str(tmp_path), format_string="best", **{"download_subtitles": True, **kwargs}
        )
        assert wrapper.download(options)
        return messages

    return go


def test_missing_language_is_reported(run):
    messages = run(_info(["en"]), subtitle_languages="en,fr")
    assert messages == [mod.tr("log_subs_languages_missing", langs="fr")]
    assert "fr" in messages[0]


def test_no_subtitles_is_reported(run):
    assert run(_info(), subtitle_languages="en") == [mod.tr("log_subs_none_available")]


def test_selected_subtitles_are_checked_too(run):
    messages = run(_info(["en"]), selected_subtitles=["en", "de"])
    assert messages == [mod.tr("log_subs_languages_missing", langs="de")]


def test_nothing_is_said_when_all_are_there_or_subtitles_are_off(run):
    assert run(_info(["en"]), subtitle_languages="en") == []
    assert run({}, download_subtitles=False, subtitle_languages="en") == []


def test_a_failing_log_callback_does_not_fail_the_download(monkeypatch, tmp_path):
    monkeypatch.setattr(_RecordingYDL, "runs", [])
    monkeypatch.setattr(mod, "YoutubeDL", _RecordingYDL)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_ffmpeg_location", lambda self: FFMPEG_DIR)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_deno_location", lambda self: DENO_PATH)
    monkeypatch.setattr(_RecordingYDL, "extract", staticmethod(lambda ydl, url: _write_output(ydl, info=_info())))

    def boom(message):
        raise RuntimeError("callback failed")

    wrapper = mod.YtDlpWrapper(log_callback=boom)
    options = DownloadOptions(
        url=URL, output_dir=str(tmp_path), format_string="best", download_subtitles=True, subtitle_languages="en"
    )
    assert wrapper.download(options)


@pytest.mark.parametrize("key", ["log_subs_none_available", "log_subs_languages_missing"])
def test_notice_texts_exist_in_both_languages(key):
    assert TRANSLATIONS["en"][key]
    assert TRANSLATIONS["he"][key]
    assert "{langs}" in TRANSLATIONS["he"]["log_subs_languages_missing"]
