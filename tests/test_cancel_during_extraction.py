"""Cancel while yt-dlp reads the page, before the first progress report.

A fake YoutubeDL stands in for yt-dlp: it talks to the ``logger`` option the
way yt-dlp does while it extracts, and it never sends a progress report. No
network, no real media.
"""

import threading
import time

import pytest

from src.backend import yt_dlp_wrapper as mod
from src.backend.download_options import DownloadOptions
from src.backend.yt_dlp_wrapper import DownloadCancelled

URL = "https://video.example.net/watch/1"


class _SlowExtractionYDL:
    """Pretends to read pages for up to ``max_seconds``, logging as it goes."""

    max_seconds = 10.0
    started = threading.Event()
    finished_reading = False

    def __init__(self, params):
        self.params = params

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=True):
        logger = self.params["logger"]
        _SlowExtractionYDL.started.set()
        deadline = time.monotonic() + self.max_seconds
        while time.monotonic() < deadline:
            logger.debug("[site] Downloading webpage")
            time.sleep(0.05)
        _SlowExtractionYDL.finished_reading = True
        return {"title": "t", "requested_downloads": []}


@pytest.fixture
def slow_ydl(monkeypatch):
    _SlowExtractionYDL.started = threading.Event()
    _SlowExtractionYDL.finished_reading = False
    monkeypatch.setattr(mod, "YoutubeDL", _SlowExtractionYDL)
    monkeypatch.setattr(mod, "_configure_ydl", lambda *a, **k: None)
    return _SlowExtractionYDL


def _run_and_cancel(tmp_path):
    wrapper = mod.YtDlpWrapper()
    result = {}

    def work():
        result["ok"] = wrapper.download(DownloadOptions(URL, str(tmp_path), "best", download_thumbnail=False))

    thread = threading.Thread(target=work)
    thread.start()
    assert _SlowExtractionYDL.started.wait(5)
    began = time.monotonic()
    wrapper.cancel_download()
    thread.join(5)
    return wrapper, result, time.monotonic() - began, thread


def test_cancel_stops_page_reading_within_a_second(slow_ydl, tmp_path):
    wrapper, result, waited, thread = _run_and_cancel(tmp_path)
    assert not thread.is_alive()
    assert result["ok"] is False
    assert waited < 1.0
    assert slow_ydl.finished_reading is False
    # A cancel is not a failure: no error text is kept.
    assert wrapper.last_error is None
    assert wrapper.user_error is None


def test_cancel_check_raises_only_while_reading():
    wrapper = mod.YtDlpWrapper()
    wrapper._stop_if_cancelled_while_reading()  # no cancel: nothing happens
    wrapper.cancel_download()
    with pytest.raises(DownloadCancelled):
        wrapper._stop_if_cancelled_while_reading()
    wrapper._transfer_started = True  # a transfer runs: the progress hook owns the cancel
    wrapper._stop_if_cancelled_while_reading()


def test_progress_report_marks_the_transfer_as_started():
    wrapper = mod.YtDlpWrapper()
    wrapper._progress_hook({"status": "downloading"})
    assert wrapper._transfer_started is True


def test_new_download_clears_the_transfer_flag():
    wrapper = mod.YtDlpWrapper()
    wrapper._transfer_started = True
    wrapper._reset_result()
    assert wrapper._transfer_started is False


def test_log_bridge_runs_the_cancel_check_on_debug_and_info():
    calls = []
    bridge = mod._YtDlpLogBridge(cancel_check=lambda: calls.append(1))
    bridge.debug("a")
    bridge.info("b")
    assert len(calls) == 2


def test_log_bridge_lets_the_cancel_error_out():
    def stop():
        raise DownloadCancelled("x")

    bridge = mod._YtDlpLogBridge(cancel_check=stop)
    with pytest.raises(DownloadCancelled):
        bridge.debug("[site] Downloading webpage")
    # Warnings and errors never raise: yt-dlp calls them from its error paths.
    bridge.warning("w")
    bridge.error("e")


def test_real_yt_dlp_passes_the_cancel_out_of_extraction():
    """The real YoutubeDL lets DownloadCancelled from the logger pass an extractor."""
    from yt_dlp.extractor.common import InfoExtractor

    class _FakeIE(InfoExtractor):
        _VALID_URL = r"https?://video\.example\.net/.*"
        reads = 0

        def _real_extract(self, url):
            for _ in range(1000):
                _FakeIE.reads += 1
                if _FakeIE.reads == 3:
                    wrapper.cancel_download()
                self.to_screen("Downloading webpage")
            return {"id": "1", "title": "t"}

    wrapper = mod.YtDlpWrapper()
    bridge = mod._YtDlpLogBridge(cancel_check=wrapper._stop_if_cancelled_while_reading)
    with mod.YoutubeDL({"logger": bridge, "quiet": True}) as ydl:
        ydl.add_info_extractor(_FakeIE())
        with pytest.raises(DownloadCancelled):
            ydl.extract_info(URL, download=False, ie_key=_FakeIE.ie_key())
    assert _FakeIE.reads == 3
