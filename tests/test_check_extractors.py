"""Tests for scripts/check_extractors.py, the weekly extractor check.

The real check needs network access to YouTube. These tests replace the
app's wrapper and playlist fetcher with fakes, so they run offline and
cover the pass and fail rules the workflow depends on.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def check_extractors(monkeypatch):
    spec = importlib.util.spec_from_file_location("check_extractors", ROOT / "scripts" / "check_extractors.py")
    module = importlib.util.module_from_spec(spec)
    # @dataclass looks the module up in sys.modules while the module runs.
    monkeypatch.setitem(sys.modules, "check_extractors", module)
    spec.loader.exec_module(module)
    return module


def _video(formats):
    return types.SimpleNamespace(title="Test title", formats=formats)


REAL_FORMATS = [
    {"format_id": "18", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a"},
    {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a"},
]
STORYBOARD = {"format_id": "sb0", "ext": "mhtml", "format_note": "storyboard", "vcodec": "none", "acodec": "none"}


def test_storyboards_are_not_real_formats(check_extractors):
    assert not check_extractors._is_real_format(STORYBOARD)
    assert all(check_extractors._is_real_format(f) for f in REAL_FORMATS)


def test_video_passes_with_real_formats(check_extractors, monkeypatch):
    from src.backend import yt_dlp_wrapper

    monkeypatch.setattr(
        yt_dlp_wrapper.YtDlpWrapper, "get_video_info", lambda self, url: _video(REAL_FORMATS + [STORYBOARD])
    )
    result = check_extractors.check_video("https://example.invalid/v")
    assert result.ok
    assert "2 formats (1 with video, 2 with audio)" in result.detail


@pytest.mark.parametrize("info", [None, _video([]), _video([STORYBOARD])])
def test_video_fails_without_real_formats(check_extractors, monkeypatch, info):
    from src.backend import yt_dlp_wrapper

    monkeypatch.setattr(yt_dlp_wrapper.YtDlpWrapper, "get_video_info", lambda self, url: info)
    assert check_extractors.check_video("https://example.invalid/v").status == "FAIL"


@pytest.mark.parametrize(("count", "ok"), [(0, False), (9, False), (10, True), (96, True)])
def test_playlist_needs_enough_entries(check_extractors, monkeypatch, count, ok):
    from src.backend import playlist_fetcher

    info = types.SimpleNamespace(title="Test playlist", videos=[object()] * count)
    monkeypatch.setattr(playlist_fetcher.PlaylistFetcher, "fetch_playlist_info", staticmethod(lambda url: info))
    assert check_extractors.check_playlist("https://example.invalid/p").ok is ok


def test_playlist_fails_when_extraction_fails(check_extractors, monkeypatch):
    from src.backend import playlist_fetcher

    monkeypatch.setattr(playlist_fetcher.PlaylistFetcher, "fetch_playlist_info", staticmethod(lambda url: None))
    assert check_extractors.check_playlist("https://example.invalid/p").status == "FAIL"


def test_main_exit_code_and_report(check_extractors, monkeypatch, tmp_path):
    R = check_extractors.Result
    passing = R("Deno", "-", "pass", "found")
    failing = R("YouTube video", "u", "FAIL", "Unexpected error:\nTraceback ...")
    blocked = R("YouTube video", "u", "blocked", check_extractors.BLOCKED_DETAIL)
    monkeypatch.setattr(check_extractors, "check_deno", lambda: passing)
    monkeypatch.setattr(check_extractors, "check_video", lambda url, title=None: failing)
    monkeypatch.setattr(check_extractors, "check_playlist", lambda url, title=None: passing)

    monkeypatch.chdir(tmp_path)
    report = tmp_path / check_extractors.REPORT_FILE
    assert check_extractors.main(["--report"]) == 1
    text = report.read_text(encoding="utf-8")
    assert "| YouTube video (u) | FAIL | Unexpected error: |" in text
    assert "<details><summary>YouTube video traceback</summary>" in text

    monkeypatch.setattr(check_extractors, "check_video", lambda url, title=None: blocked)
    assert check_extractors.main([]) == 2

    monkeypatch.setattr(check_extractors, "check_video", lambda url, title=None: passing)
    assert check_extractors.main([]) == 0


def _log_bot_check(url):
    from src.utils.logger import get_logger

    try:
        raise RuntimeError("ERROR: [youtube] x: Sign in to confirm you\u2019re not a bot. Use --cookies")
    except RuntimeError:
        get_logger().exception("Error extracting video info")
    return None


def test_bot_check_is_blocked_not_failed(check_extractors, monkeypatch):
    from src.backend import playlist_fetcher, yt_dlp_wrapper

    monkeypatch.setattr(yt_dlp_wrapper.YtDlpWrapper, "get_video_info", lambda self, url: _log_bot_check(url))
    monkeypatch.setattr(playlist_fetcher.PlaylistFetcher, "fetch_playlist_info", staticmethod(_log_bot_check))
    for result in (
        check_extractors.check_video("https://example.invalid/v"),
        check_extractors.check_playlist("https://example.invalid/p"),
    ):
        assert result.status == "blocked"
        assert not result.ok


def test_unexpected_exception_is_a_failure(check_extractors):
    def boom():
        raise RuntimeError("network down")

    result = check_extractors._run("YouTube video", "u", boom)
    assert result.status == "FAIL"
    assert "network down" in result.detail


# --- TikTok. Nothing here sends a request: the wrapper is replaced by fakes. ---

TIKTOK_AUDIO_ONLY = [{"format_id": "audio", "ext": "m4a", "vcodec": "none", "acodec": "aac"}]


@pytest.fixture
def on_actions(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")


def _log_error(text):
    """A fake get_video_info that logs `text` the way the wrapper does and returns None."""

    def fake(self, url):
        from src.utils.logger import get_logger

        try:
            raise RuntimeError(text)
        except RuntimeError:
            get_logger().exception("Error extracting video info")
        return None

    return fake


def _patch_video_info(monkeypatch, fake):
    from src.backend import yt_dlp_wrapper

    monkeypatch.setattr(yt_dlp_wrapper.YtDlpWrapper, "get_video_info", fake)


def test_tiktok_check_passes_with_a_real_format(check_extractors, monkeypatch, on_actions):
    _patch_video_info(monkeypatch, lambda self, url: _video(TIKTOK_AUDIO_ONLY + [STORYBOARD]))
    result = check_extractors.check_tiktok_video("https://example.invalid/t")
    assert result.ok
    assert result.name == "TikTok video"


@pytest.mark.parametrize("info", [_video([]), _video([STORYBOARD])])
def test_tiktok_check_fails_without_real_formats(check_extractors, monkeypatch, on_actions, info):
    _patch_video_info(monkeypatch, lambda self, url: info)
    assert check_extractors.check_tiktok_video("https://example.invalid/v").status == "FAIL"


@pytest.mark.parametrize(
    "text",
    [
        "ERROR: [TikTok] 123: Unable to extract universal data for rehydration",
        "ERROR: [TikTok] 123: Video not available, status code 10101",
        "ERROR: [TikTok] 123: Unable to download webpage: HTTP Error 500: Internal Server Error",
        "ERROR: [TikTok] 123: Unable to solve JS challenge",
        "ERROR: [TikTok] 123: Unable to extract video data",
    ],
)
def test_tiktok_real_extraction_failure_is_a_failure(check_extractors, monkeypatch, on_actions, text):
    _patch_video_info(monkeypatch, _log_error(text))
    assert check_extractors.check_tiktok_video("https://example.invalid/v").status == "FAIL"


@pytest.mark.parametrize(
    "text",
    [
        "ERROR: [TikTok] 123: Your IP address is blocked from accessing this post",
        "ERROR: [TikTok] 123: TikTok is requiring login for access to this content",
        "ERROR: [TikTok] 123: You do not have permission to view this post. Log into an account that has access",
        "ERROR: [TikTok] 123: Unable to download webpage: HTTP Error 403: Forbidden",
        "ERROR: [TikTok] 123: Unable to download webpage: HTTP Error 429: Too Many Requests",
        "ERROR: [TikTok] 123: Please complete the captcha",
    ],
)
def test_tiktok_block_is_blocked_not_failed(check_extractors, monkeypatch, on_actions, text):
    _patch_video_info(monkeypatch, _log_error(text))
    result = check_extractors.check_tiktok_video("https://example.invalid/v")
    assert result.status == "blocked"
    assert result.detail == check_extractors.TIKTOK_BLOCKED_DETAIL
    assert check_extractors.exit_code([result]) == 2


def test_tiktok_block_text_is_not_a_youtube_block(check_extractors):
    result = check_extractors._extraction_failed("YouTube video", "u", ["Your IP address is blocked"])
    assert result.status == "FAIL"


def test_tiktok_check_refuses_to_run_off_github_actions(check_extractors, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    _patch_video_info(monkeypatch, lambda self, url: pytest.fail("a request was made"))
    with pytest.raises(RuntimeError, match="GitHub Actions"):
        check_extractors.check_tiktok_video("https://example.invalid/t")


def test_main_tiktok_does_nothing_off_github_actions(check_extractors, monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        check_extractors, "check_tiktok_video", lambda url, title=None: pytest.fail("a request was made")
    )
    assert check_extractors.main(["--site", "tiktok", "--report"]) == 3
    assert "only on GitHub Actions" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_main_tiktok_writes_its_own_report(check_extractors, monkeypatch, tmp_path, on_actions):
    R = check_extractors.Result
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(check_extractors, "check_deno", lambda: pytest.fail("YouTube check ran"))
    monkeypatch.setattr(check_extractors, "check_video", lambda url, title=None: pytest.fail("YouTube check ran"))
    monkeypatch.setattr(
        check_extractors,
        "check_tiktok_video",
        lambda url, title=None: R("TikTok video", url, "blocked", "TikTok blocked"),
    )
    assert check_extractors.main(["--site", "tiktok", "--report"]) == 2
    text = (tmp_path / check_extractors.TIKTOK_REPORT_FILE).read_text(encoding="utf-8")
    assert "| TikTok video (" in text
    assert not (tmp_path / check_extractors.REPORT_FILE).exists()


def test_main_default_site_is_youtube_and_sends_nothing_to_tiktok(check_extractors, monkeypatch, tmp_path):
    R = check_extractors.Result
    ok = R("x", "-", "pass", "ok")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(check_extractors, "check_deno", lambda: ok)
    monkeypatch.setattr(check_extractors, "check_video", lambda url, title=None: ok)
    monkeypatch.setattr(check_extractors, "check_playlist", lambda url, title=None: ok)
    monkeypatch.setattr(check_extractors, "check_tiktok_video", lambda url, title=None: pytest.fail("TikTok check ran"))
    assert check_extractors.main([]) == 0


# --- Link selection. The links come from the vendored yt-dlp tests. ---

LINK_NAMES = ("VIDEO_URL", "PLAYLIST_URL", "TIKTOK_VIDEO_URL")


def _t(url="https://site.example/v/1", **extra):
    return {"url": url, "info_dict": {"id": "1", "title": "T"}, **extra}


def test_script_and_tests_name_no_media(check_extractors):
    assert not any(hasattr(check_extractors, name) for name in LINK_NAMES)
    for path in (ROOT / "scripts" / "check_extractors.py", Path(__file__)):
        text = path.read_text(encoding="utf-8")
        # The needles are split so that this file does not match itself.
        for needle in ("youtube.com/watch" + "?v=", "tiktok.com/" + "@", "list=" + "PL"):
            assert needle not in text


def test_video_rule_skips_unsuitable_tests(check_extractors):
    ce = check_extractors
    tests = [
        {"url": "https://site.example/a", "only_matching": True},
        {"url": "https://site.example/b"},  # no info_dict
        _t("bare-id"),  # not a URL
        _t("https://site.example/skipped", skip="gone"),
        _t("https://site.example/ok"),
        _t("https://site.example/later"),
    ]
    assert ce.pick_test(tests, ce._fits_video).url == "https://site.example/ok"


def test_playlist_rule_needs_a_playlist_url_and_enough_entries(check_extractors):
    ce = check_extractors
    n = ce.MIN_PLAYLIST_ENTRIES
    tests = [
        _t("https://site.example/playlist?list=a", playlist_count=n - 1),
        _t("https://site.example/channel/b", playlist_mincount=n + 5),
        _t("https://site.example/playlist?list=c", playlist_mincount=n, skip="gone"),
        _t("https://site.example/playlist?list=d"),
        _t("https://site.example/playlist?list=e", playlist_count=n),
        _t("https://site.example/playlist?list=f", playlist_mincount=n + 1),
    ]
    assert ce.pick_test(tests, ce._fits_playlist).url == "https://site.example/playlist?list=e"


def test_tiktok_rule_prefers_the_web_note(check_extractors):
    ce = check_extractors
    tests = [
        _t("https://site.example/@a/video/1"),
        _t("https://site.example/@b/video/2", skip="Unavailable"),
        _t("https://site.example/@c/video/3", skip="only audio available via web"),
        _t("https://site.example/@d/photo/4"),
    ]
    picked = ce.pick_test(tests, ce._fits_tiktok, ce._tiktok_rank)
    assert picked.url == "https://site.example/@c/video/3"
    no_web = [t for t in tests if "skip" not in t or t["skip"] == "Unavailable"]
    assert ce.pick_test(no_web, ce._fits_tiktok, ce._tiktok_rank).url == "https://site.example/@a/video/1"


def test_no_suitable_test_fails_with_a_clear_message(check_extractors, monkeypatch):
    ce = check_extractors
    with pytest.raises(ce.NoSuitableTest, match="FakeIE._TESTS"):
        ce.pick_test([{"url": "https://site.example/x", "only_matching": True}], ce._fits_video, label="FakeIE")
    monkeypatch.setattr(ce, "_load_tests", lambda source: [])
    result = ce._run("YouTube video", "-", ce._video_check)
    assert result.status == "FAIL"
    assert "No suitable test" in result.detail
    assert ce.exit_code([result]) == 1


@pytest.mark.parametrize(
    ("title", "expected"),
    [("Plain title", "Plain title"), ("md5:abc", None), ("re:^x", None), ("", None), (5, None)],
)
def test_expected_title_only_when_stable(check_extractors, title, expected):
    test = {"url": "https://site.example/v", "info_dict": {"title": title}}
    assert check_extractors.pick_test([test], lambda t: True).title == expected


def test_title_difference_is_a_note_not_a_failure(check_extractors, monkeypatch):
    _patch_video_info(monkeypatch, lambda self, url: _video(REAL_FORMATS))
    result = check_extractors.check_video("https://example.invalid/v", "Another title")
    assert result.ok
    assert "title differs" in result.detail
    assert "title differs" not in check_extractors.check_video("https://example.invalid/v", "Test title").detail


def test_real_vendored_tests_give_all_three_links(check_extractors):
    ce = check_extractors
    video, playlist, tiktok = ce.select_video(), ce.select_playlist(), ce.select_tiktok()
    assert "youtube.com" in video.url
    assert ce.PLAYLIST_URL_PART in playlist.url
    assert "tiktok.com" in tiktok.url
