"""Thumbnail loading in the Video Info dialog: a refused thumbnail is a warning, not a trace."""

import urllib.error
from email.message import Message
from unittest.mock import patch

import pytest

from src.models.video_info import VideoInfo
from src.ui import video_info_dialog as vid
from src.utils.translations import tr

THUMB = "https://img.example.org/thumb.jpg"


def _http_error(code: int, reason: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(THUMB, code, reason, Message(), None)


def _dialog(qapp, side_effect):
    info = VideoInfo(title="t", url="https://www.youtube.com/watch?v=x", thumbnail=THUMB)
    with (
        patch.object(vid.urllib.request, "urlopen", side_effect=side_effect),
        patch.object(vid, "logger") as log,
    ):
        dialog = vid.VideoInfoDialog(info)
    return dialog, log


@pytest.mark.parametrize(
    "error",
    [
        _http_error(403, "Forbidden"),
        urllib.error.URLError("timed out"),
        TimeoutError("read timed out"),
    ],
)
def test_refused_thumbnail_logs_one_warning_without_trace(qapp, error):
    dialog, log = _dialog(qapp, error)
    assert dialog.thumbnail_label.text() == tr("text_failed_load_thumbnail")
    log.exception.assert_not_called()
    log.warning.assert_called_once()
    assert log.warning.call_args.args[0].startswith("Thumbnail not loaded: ")


def test_http_403_reason_in_warning(qapp):
    _, log = _dialog(qapp, _http_error(403, "Forbidden"))
    assert log.warning.call_args.args[0] == "Thumbnail not loaded: HTTP 403 Forbidden"


def test_unexpected_error_still_logs_the_trace(qapp):
    dialog, log = _dialog(qapp, ValueError("bug"))
    assert dialog.thumbnail_label.text() == tr("text_failed_load_thumbnail")
    log.exception.assert_called_once_with("Error loading thumbnail")


def test_error_text_is_one_short_line():
    text = vid._thumbnail_error_text(_http_error(403, "Forbidden\r\nInjected: line"))
    assert "\n" not in text
    assert "\r" not in text
    assert text == "HTTP 403 Forbidden Injected: line"
    assert len(vid._thumbnail_error_text(urllib.error.URLError("x" * 500))) == 200


def test_error_text_for_other_errors():
    assert vid._thumbnail_error_text(urllib.error.URLError("timed out")) == "timed out"
    assert vid._thumbnail_error_text(TimeoutError("slow")) == "TimeoutError: slow"
