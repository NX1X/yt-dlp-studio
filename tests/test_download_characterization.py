"""Characterization tests for ``YtDlpWrapper.download()``.

These tests pin what the download flow hands to yt-dlp, so a refactor of
``download()`` cannot change behavior unnoticed. For each input they record:

- the exact options dict passed to ``YoutubeDL(...)``, postprocessors included,
- the post-processors added with ``add_post_processor`` (duplicate numbering),
- whether subtitle failures were made non-fatal,
- the result: return value, ``last_output_files``, ``last_title``, ``last_error``.

The expected values were recorded from the code before the refactor. A change
here is a change of behavior, so it needs a reason in the PR.

Changed on purpose in 0.5.0 (each change is marked "Fixed in 0.5.0" below):

- With metadata on, FFmpegMetadata now stays in the post-processor list when
  other post-processors exist. Before, the later list replaced it. The
  "postprocessors" key is now always the last option.
Changed on purpose in the site-gaps fix (marked "Fixed with the site-gaps fix"):

- The video template is "%(title).150s%(height&_{}p|)s.%(ext)s": the "_720p" part
  is left out when the format has no height, so no "_NAp" in the name.
- The height-capped presets also accept formats without a height and fall
  back to the smallest format (see ``_height_capped`` in constants.py).
- "writeannotations" is gone: the vendored engine does nothing with it.
- Duplicate numbering adds a second post-processor, at "after_video", that
  puts the plain template back after each item.

- The metadata and comments files take the base name of the video
  ("name_metadata.txt", "name Comments.txt"), not "name.info_metadata.txt",
  and "name.description" is renamed to "name_description.txt".

YoutubeDL is replaced by a recording fake; no network is used.
"""

from __future__ import annotations

import json
import os
import time

import pytest

from src.backend import yt_dlp_wrapper as mod
from src.backend.download_options import DownloadOptions
from src.backend.download_worker import DownloadWorker
from src.models.download_task import DownloadTask, TaskStatus
from src.utils.constants import QUALITY_NAMES

FFMPEG_DIR = "/opt/ffmpeg"
DENO_PATH = "/opt/deno/deno"
URL = "https://www.youtube.com/watch?v=abc123"
OUT = "<OUT>"


class _RecordingYDL:
    """Fake YoutubeDL that records how the wrapper configures it."""

    runs: list[dict] = []
    # Called as extract(ydl, url) for download=True; returns the info dict.
    extract = None

    def __init__(self, params=None):
        self.params = params or {}
        self.added = []
        self._original_write_subtitles = self._write_subtitles_impl
        self._write_subtitles = self._original_write_subtitles
        type(self).runs.append({"ydl": self, "params": self.params})

    def _write_subtitles_impl(self, info, filename):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def add_post_processor(self, pp, when="post_process"):
        self.added.append((pp, when))

    def report_warning(self, msg):
        pass

    def process_ie_result(self, ie_result, *args, **kwargs):
        # The automatic-folder hook wraps this method on the instance.
        return ie_result

    def extract_info(self, url, download=True):
        if not download:
            return {"id": "abc123", "title": "Probe Title"}
        return type(self).extract(self, url)


def _write_output(ydl, name="Clip_720p.mp4", info=None):
    """Write one output file into the template's folder and report it."""
    folder = os.path.dirname(ydl.params["outtmpl"])
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write("data")
    result = {"id": "abc123", "title": "Clip", "requested_downloads": [{"filepath": path}]}
    result.update(info or {})
    return result


@pytest.fixture
def fake_ydl(monkeypatch):
    _RecordingYDL.runs = []
    _RecordingYDL.extract = staticmethod(lambda ydl, url: _write_output(ydl))
    monkeypatch.setattr(mod, "YoutubeDL", _RecordingYDL)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_ffmpeg_location", lambda self: FFMPEG_DIR)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_deno_location", lambda self: DENO_PATH)
    # The comments post-processing waits 1 s for yt-dlp; skip that here.
    monkeypatch.setattr(time, "sleep", lambda s: None)
    yield _RecordingYDL
    assert not mod._reserved_outputs, "a download left a reservation behind"


def _normalize(value, out_dir):
    """Replace the temporary output folder with ``<OUT>`` (and use ``/``)."""
    if isinstance(value, str):
        if value.startswith(out_dir):
            return OUT + value[len(out_dir) :].replace(os.sep, "/")
        return value
    if isinstance(value, list):
        return [_normalize(v, out_dir) for v in value]
    if isinstance(value, dict):
        return {k: _normalize(v, out_dir) for k, v in value.items()}
    return value


def _call_download(wrapper, **kwargs):
    """The one place that knows how download() is called."""
    return wrapper.download(DownloadOptions(**kwargs))


def _snapshot(wrapper, run, ok, out_dir):
    ydl = run["ydl"]
    params = dict(run["params"])

    # Objects, not config: check them here and keep them out of the snapshot.
    assert params.pop("progress_hooks") == [wrapper._progress_hook]
    assert isinstance(params.pop("logger"), mod._YtDlpLogBridge)

    added = []
    for pp, when in ydl.added:
        assert isinstance(pp, mod._DuplicateNumberingPP)
        added.append(
            {
                "when": when,
                "template": _normalize(pp._template, out_dir),
                "audio_format": pp._audio_format,
            }
        )
    return {
        "ydl_opts": _normalize(params, out_dir),
        "added_pps": added,
        "subtitles_non_fatal": ydl._write_subtitles is not ydl._original_write_subtitles,
        "ok": ok,
        "last_output_files": [_normalize(p, out_dir) for p in wrapper.last_output_files],
        "last_title": wrapper.last_title,
        "last_error": wrapper.last_error,
    }


def _run_wrapper(tmp_path, fake, **kwargs):
    out_dir = str(tmp_path)
    params = {"url": URL, "output_dir": out_dir, "format_string": "bestvideo+bestaudio/best"}
    params.update(kwargs)
    wrapper = mod.YtDlpWrapper()
    ok = _call_download(wrapper, **params)
    (run,) = fake.runs
    return _snapshot(wrapper, run, ok, out_dir)


def _capped(height):
    """The height-capped format string, written out (not built by the code under test)."""
    return f"bestvideo[height<=?{height}]+bestaudio/best[height<=?{height}][vcodec!=?none]/worstvideo+bestaudio/worst"


# Base options every download gets (with FFmpeg and Deno found).
_BASE = {
    "format": "bestvideo+bestaudio/best",
    "outtmpl": OUT + "/%(title).150s%(height&_{}p|)s.%(ext)s",
    "quiet": False,
    "no_warnings": False,
    "windowsfilenames": True,
    "trim_file_name": 240,
    "ignoreerrors": "only_download",
    "noplaylist": True,
    "nooverwrites": True,
    "ffmpeg_location": FFMPEG_DIR,
    "js_runtimes": {"deno": {"path": DENO_PATH}},
}


def _audio_tmpl(codec="mp3", quality="192"):
    # Lossless formats and "Best (VBR)" ("0") have no bitrate in the name.
    if codec in ("flac", "wav") or quality == "0":
        return OUT + "/%(title).150s.%(ext)s"
    return OUT + f"/%(title).150s_{quality}kbps.%(ext)s"


_AUDIO_BASE = {
    **_BASE,
    "format": "bestaudio",
    "outtmpl": _audio_tmpl(),
    "keepvideo": False,
}
_THUMB_PP = {"key": "FFmpegThumbnailsConvertor", "format": "jpg"}
_METADATA_PP = {"key": "FFmpegMetadata", "add_infojson": "if_exists"}
_EMBED_SUBS_PP = {"key": "FFmpegEmbedSubtitle"}
_SUBS = {
    "writesubtitles": True,
    "writeautomaticsub": True,
    "subtitlesformat": "srt",
    "sleep_interval_subtitles": 2,
}
_METADATA = {
    "writeinfojson": True,
    "clean_infojson": False,
    "writedescription": True,
    "getcomments": True,
}
_VIDEO_TEMPLATE = OUT + "/%(title).150s%(height&_{}p|)s.%(ext)s"
# Fixed with the site-gaps fix: the second entry puts the plain template back.
_VIDEO_NUMBERING = [
    {"when": "video", "template": _VIDEO_TEMPLATE, "audio_format": None},
    {"when": "after_video", "template": _VIDEO_TEMPLATE, "audio_format": None},
]


def _audio_pp(codec, quality):
    return {
        "key": "FFmpegExtractAudio",
        "preferredcodec": codec,
        "preferredquality": quality,
        "nopostoverwrites": False,
    }


def _audio_numbering(codec, quality="192"):
    template = _audio_tmpl(codec, quality)
    return [
        {"when": "video", "template": template, "audio_format": codec},
        {"when": "after_video", "template": template, "audio_format": codec},
    ]


# name -> (download() keyword arguments, expected ydl_opts, expected added pps, subtitles non-fatal)
CASES = {
    "video_defaults": (
        {},
        {**_BASE, "writethumbnail": True, "postprocessors": [_THUMB_PP]},
        _VIDEO_NUMBERING,
        False,
    ),
    "video_no_thumbnail_no_postprocessors": (
        {"download_thumbnail": False},
        dict(_BASE),
        _VIDEO_NUMBERING,
        False,
    ),
    "video_720p_mp4": (
        {
            "format_string": _capped(720),
            "video_container": "mp4",
            "download_thumbnail": False,
        },
        {
            **_BASE,
            "format": _capped(720),
            "merge_output_format": "mp4",
        },
        _VIDEO_NUMBERING,
        False,
    ),
    "video_mkv": (
        {"video_container": "mkv", "download_thumbnail": False},
        {**_BASE, "merge_output_format": "mkv"},
        _VIDEO_NUMBERING,
        False,
    ),
    "video_webm": (
        {"video_container": "webm", "download_thumbnail": False},
        {**_BASE, "merge_output_format": "webm"},
        _VIDEO_NUMBERING,
        False,
    ),
    "video_speed_limit": (
        {"speed_limit": 512, "download_thumbnail": False},
        {**_BASE, "ratelimit": 512 * 1024},
        _VIDEO_NUMBERING,
        False,
    ),
    "video_negative_speed_limit_ignored": (
        {"speed_limit": -5, "download_thumbnail": False},
        dict(_BASE),
        _VIDEO_NUMBERING,
        False,
    ),
    "video_no_auto_number": (
        {"auto_number_duplicates": False, "download_thumbnail": False},
        dict(_BASE),
        [],
        False,
    ),
    "playlist_url_still_single_video": (
        {"url": URL + "&list=PL0123456789", "download_thumbnail": False},
        dict(_BASE),
        _VIDEO_NUMBERING,
        False,
    ),
    "subtitles_from_language_string": (
        {"download_subtitles": True, "subtitle_languages": " en, he ,,es ", "download_thumbnail": False},
        {**_BASE, **_SUBS, "subtitleslangs": ["en", "he", "es"], "postprocessors": [_EMBED_SUBS_PP]},
        _VIDEO_NUMBERING,
        True,
    ),
    "subtitles_selected_list_wins": (
        {
            "download_subtitles": True,
            "subtitle_languages": "fr",
            "selected_subtitles": ["en", "iw"],
            "download_thumbnail": False,
        },
        {**_BASE, **_SUBS, "subtitleslangs": ["en", "iw"], "postprocessors": [_EMBED_SUBS_PP]},
        _VIDEO_NUMBERING,
        True,
    ),
    "subtitles_empty_selection_falls_back": (
        {"download_subtitles": True, "subtitle_languages": "de", "selected_subtitles": [], "download_thumbnail": False},
        {**_BASE, **_SUBS, "subtitleslangs": ["de"], "postprocessors": [_EMBED_SUBS_PP]},
        _VIDEO_NUMBERING,
        True,
    ),
    "subtitles_off_ignores_selection": (
        {"download_subtitles": False, "selected_subtitles": ["en"], "download_thumbnail": False},
        dict(_BASE),
        _VIDEO_NUMBERING,
        False,
    ),
    "subtitles_and_thumbnail": (
        {"download_subtitles": True, "subtitle_languages": "en"},
        {
            **_BASE,
            **_SUBS,
            "subtitleslangs": ["en"],
            "writethumbnail": True,
            "postprocessors": [_THUMB_PP, _EMBED_SUBS_PP],
        },
        _VIDEO_NUMBERING,
        True,
    ),
    "metadata_only_keeps_ffmpeg_metadata": (
        {"download_metadata": True, "download_thumbnail": False},
        {**_BASE, **_METADATA, "postprocessors": [_METADATA_PP]},
        _VIDEO_NUMBERING,
        False,
    ),
    # Fixed in 0.5.0: up to 0.4.1 the later postprocessors list replaced the
    # one that held FFmpegMetadata, so the metadata was never embedded when
    # any other pp was configured. It now runs last.
    "metadata_with_thumbnail_keeps_ffmpeg_metadata": (
        {"download_metadata": True},
        {**_BASE, **_METADATA, "writethumbnail": True, "postprocessors": [_THUMB_PP, _METADATA_PP]},
        _VIDEO_NUMBERING,
        False,
    ),
    "comments_only": (
        {"download_comments": True, "download_thumbnail": False},
        {**_BASE, "getcomments": True, "writeinfojson": True},
        _VIDEO_NUMBERING,
        False,
    ),
    "subtitles_and_comments_space_requests": (
        {"download_subtitles": True, "download_comments": True, "download_thumbnail": False},
        {
            **_BASE,
            **_SUBS,
            "subtitleslangs": ["en"],
            "getcomments": True,
            "writeinfojson": True,
            "sleep_interval_requests": 1,
            "postprocessors": [_EMBED_SUBS_PP],
        },
        _VIDEO_NUMBERING,
        True,
    ),
    "everything_on": (
        {
            "download_subtitles": True,
            "selected_subtitles": ["en"],
            "download_metadata": True,
            "download_comments": True,
            "video_container": "mp4",
            "speed_limit": 100,
        },
        {
            **_BASE,
            **_SUBS,
            **_METADATA,
            "subtitleslangs": ["en"],
            "merge_output_format": "mp4",
            "ratelimit": 100 * 1024,
            "writethumbnail": True,
            "sleep_interval_requests": 1,
            # Fixed in 0.5.0: FFmpegMetadata was dropped here.
            "postprocessors": [_THUMB_PP, _EMBED_SUBS_PP, _METADATA_PP],
        },
        _VIDEO_NUMBERING,
        True,
    ),
    "audio_with_metadata_tags_the_audio_file": (
        {"audio_only": True, "download_metadata": True, "download_thumbnail": False},
        {**_AUDIO_BASE, **_METADATA, "postprocessors": [_audio_pp("mp3", "192"), _METADATA_PP]},
        _audio_numbering("mp3"),
        False,
    ),
    "audio_mp3_192_default_thumbnail": (
        {"audio_only": True},
        {**_AUDIO_BASE, "writethumbnail": True, "postprocessors": [_audio_pp("mp3", "192"), _THUMB_PP]},
        _audio_numbering("mp3"),
        False,
    ),
    "audio_ignores_container_and_format_string": (
        {
            "audio_only": True,
            "video_container": "mkv",
            "format_string": "best[height<=360]",
            "download_thumbnail": False,
        },
        {**_AUDIO_BASE, "postprocessors": [_audio_pp("mp3", "192")]},
        _audio_numbering("mp3"),
        False,
    ),
    "audio_with_subtitles_does_not_embed": (
        {"audio_only": True, "download_subtitles": True, "download_thumbnail": False},
        {**_AUDIO_BASE, **_SUBS, "subtitleslangs": ["en"], "postprocessors": [_audio_pp("mp3", "192")]},
        _audio_numbering("mp3"),
        True,
    ),
    "audio_no_auto_number": (
        {"audio_only": True, "auto_number_duplicates": False, "download_thumbnail": False},
        {**_AUDIO_BASE, "postprocessors": [_audio_pp("mp3", "192")]},
        [],
        False,
    ),
}

_AUDIO_FORMAT_CASES = [("mp3", "320"), ("m4a", "256"), ("opus", "128"), ("flac", "0"), ("wav", "192"), ("vorbis", "0")]
for _codec, _quality in _AUDIO_FORMAT_CASES:
    CASES[f"audio_{_codec}_{_quality}"] = (
        {"audio_only": True, "audio_format": _codec, "audio_quality": _quality, "download_thumbnail": False},
        {**_AUDIO_BASE, "outtmpl": _audio_tmpl(_codec, _quality), "postprocessors": [_audio_pp(_codec, _quality)]},
        _audio_numbering(_codec, _quality),
        False,
    )


# Added for the 1.3.0 refactor safety net: network, codec, format and file name options.


def _numbering(template, audio_format=None):
    return [
        {"when": "video", "template": template, "audio_format": audio_format},
        {"when": "after_video", "template": template, "audio_format": audio_format},
    ]


_PROXY = "http://proxy.example.net:8080"
_UPLOADER_TEMPLATE = OUT + "/%(uploader)s - %(title).150s.%(ext)s"
_DATE_TEMPLATE = OUT + "/%(upload_date>%Y-%m-%d)s - %(title).150s.%(ext)s"
_CUSTOM_TEMPLATE = OUT + "/%(id)s - %(title).100s.%(ext)s"

_NO_THUMB = {"download_thumbnail": False}
CASES.update(
    {
        "cookies_browser_default_profile": (
            {"cookies_browser": "firefox", **_NO_THUMB},
            {**_BASE, "cookiesfrombrowser": ("firefox", None, None, None)},
            _VIDEO_NUMBERING,
            False,
        ),
        "cookies_browser_with_profile": (
            {"cookies_browser": "chrome", "cookies_profile": "Work", **_NO_THUMB},
            {**_BASE, "cookiesfrombrowser": ("chrome", "Work", None, None)},
            _VIDEO_NUMBERING,
            False,
        ),
        "cookies_profile_without_browser_is_ignored": (
            {"cookies_profile": "Work", **_NO_THUMB},
            dict(_BASE),
            _VIDEO_NUMBERING,
            False,
        ),
        "proxy": (
            {"proxy": _PROXY, **_NO_THUMB},
            {**_BASE, "proxy": _PROXY},
            _VIDEO_NUMBERING,
            False,
        ),
        "proxy_and_cookies_come_after_the_format_options": (
            {"proxy": _PROXY, "cookies_browser": "edge", "video_codec": "h264", **_NO_THUMB},
            {
                **_BASE,
                "format_sort": ["vcodec:h264"],
                "proxy": _PROXY,
                "cookiesfrombrowser": ("edge", None, None, None),
            },
            _VIDEO_NUMBERING,
            False,
        ),
        "video_codec_h264": (
            {"video_codec": "h264", **_NO_THUMB},
            {**_BASE, "format_sort": ["vcodec:h264"]},
            _VIDEO_NUMBERING,
            False,
        ),
        "video_codec_h265": (
            {"video_codec": "h265", **_NO_THUMB},
            {**_BASE, "format_sort": ["vcodec:h265"]},
            _VIDEO_NUMBERING,
            False,
        ),
        "video_codec_vp9": (
            {"video_codec": "vp9", **_NO_THUMB},
            {**_BASE, "format_sort": ["vcodec:vp9"]},
            _VIDEO_NUMBERING,
            False,
        ),
        "video_codec_av1": (
            {"video_codec": "av1", **_NO_THUMB},
            {**_BASE, "format_sort": ["vcodec:av01"]},
            _VIDEO_NUMBERING,
            False,
        ),
        "audio_codec_aac": (
            {"audio_codec": "aac", **_NO_THUMB},
            {**_BASE, "format_sort": ["acodec:aac"]},
            _VIDEO_NUMBERING,
            False,
        ),
        "audio_codec_opus": (
            {"audio_codec": "opus", **_NO_THUMB},
            {**_BASE, "format_sort": ["acodec:opus"]},
            _VIDEO_NUMBERING,
            False,
        ),
        "audio_codec_vorbis": (
            {"audio_codec": "vorbis", **_NO_THUMB},
            {**_BASE, "format_sort": ["acodec:vorbis"]},
            _VIDEO_NUMBERING,
            False,
        ),
        "video_and_audio_codec_video_first": (
            {"video_codec": "av1", "audio_codec": "opus", "video_container": "mkv", **_NO_THUMB},
            {**_BASE, "merge_output_format": "mkv", "format_sort": ["vcodec:av01", "acodec:opus"]},
            _VIDEO_NUMBERING,
            False,
        ),
        "unknown_codecs_are_ignored": (
            {"video_codec": "nope", "audio_codec": "nope", **_NO_THUMB},
            dict(_BASE),
            _VIDEO_NUMBERING,
            False,
        ),
        "codecs_with_a_quality_preset": (
            {"format_string": _capped(1080), "video_codec": "h264", "audio_codec": "aac", **_NO_THUMB},
            {**_BASE, "format": _capped(1080), "format_sort": ["vcodec:h264", "acodec:aac"]},
            _VIDEO_NUMBERING,
            False,
        ),
        "audio_only_ignores_codec_preferences": (
            {"audio_only": True, "video_codec": "h264", "audio_codec": "aac", **_NO_THUMB},
            {**_AUDIO_BASE, "postprocessors": [_audio_pp("mp3", "192")]},
            _audio_numbering("mp3"),
            False,
        ),
        "custom_format_replaces_preset_and_codecs": (
            {"custom_format": "bv*[height<=480]+ba/b", "video_codec": "h264", "audio_codec": "aac", **_NO_THUMB},
            {**_BASE, "format": "bv*[height<=480]+ba/b"},
            _VIDEO_NUMBERING,
            False,
        ),
        "custom_format_keeps_the_container": (
            {"custom_format": "18", "video_container": "mp4", **_NO_THUMB},
            {**_BASE, "format": "18", "merge_output_format": "mp4"},
            _VIDEO_NUMBERING,
            False,
        ),
        "custom_format_beats_audio_only_selector": (
            {"custom_format": "ba[ext=m4a]", "audio_only": True, "audio_format": "m4a", **_NO_THUMB},
            {**_AUDIO_BASE, "format": "ba[ext=m4a]", "postprocessors": [_audio_pp("m4a", "192")]},
            _audio_numbering("m4a"),
            False,
        ),
        "filename_preset_uploader_title": (
            {"filename_preset": "uploader_title", **_NO_THUMB},
            {**_BASE, "outtmpl": _UPLOADER_TEMPLATE},
            _numbering(_UPLOADER_TEMPLATE),
            False,
        ),
        "filename_preset_date_title": (
            {"filename_preset": "date_title", **_NO_THUMB},
            {**_BASE, "outtmpl": _DATE_TEMPLATE},
            _numbering(_DATE_TEMPLATE),
            False,
        ),
        "filename_preset_applies_to_audio": (
            {"filename_preset": "date_title", "audio_only": True, **_NO_THUMB},
            {**_AUDIO_BASE, "outtmpl": _DATE_TEMPLATE, "postprocessors": [_audio_pp("mp3", "192")]},
            _numbering(_DATE_TEMPLATE, "mp3"),
            False,
        ),
        "filename_preset_custom": (
            {"filename_preset": "custom", "custom_filename_template": "%(id)s - %(title).100s.%(ext)s", **_NO_THUMB},
            {**_BASE, "outtmpl": _CUSTOM_TEMPLATE},
            _numbering(_CUSTOM_TEMPLATE),
            False,
        ),
        "filename_preset_custom_without_template_uses_default": (
            {"filename_preset": "custom", "custom_filename_template": "", **_NO_THUMB},
            dict(_BASE),
            _VIDEO_NUMBERING,
            False,
        ),
        "filename_unknown_preset_uses_default": (
            {"filename_preset": "nope", **_NO_THUMB},
            dict(_BASE),
            _VIDEO_NUMBERING,
            False,
        ),
        "custom_template_text_ignored_by_other_presets": (
            {"filename_preset": "uploader_title", "custom_filename_template": "%(id)s.%(ext)s", **_NO_THUMB},
            {**_BASE, "outtmpl": _UPLOADER_TEMPLATE},
            _numbering(_UPLOADER_TEMPLATE),
            False,
        ),
    }
)


@pytest.mark.parametrize("name", list(CASES))
def test_ydl_options_matrix(name, tmp_path, fake_ydl):
    kwargs, expected_opts, expected_added, subs_non_fatal = CASES[name]
    snap = _run_wrapper(tmp_path, fake_ydl, **kwargs)
    assert snap["ydl_opts"] == expected_opts
    assert snap["added_pps"] == expected_added
    assert snap["subtitles_non_fatal"] is subs_non_fatal
    assert snap["ok"] is True
    assert snap["last_output_files"] == [OUT + "/Clip_720p.mp4"]
    assert snap["last_title"] == "Clip"
    assert snap["last_error"] is None


def test_options_without_ffmpeg_and_deno(tmp_path, fake_ydl, monkeypatch):
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_ffmpeg_location", lambda self: None)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_deno_location", lambda self: None)
    snap = _run_wrapper(tmp_path, fake_ydl, download_thumbnail=False)
    expected = {k: v for k, v in _BASE.items() if k not in ("ffmpeg_location", "js_runtimes")}
    assert snap["ydl_opts"] == expected


def test_option_key_order_is_kept(tmp_path, fake_ydl):
    """The options dict is logged as JSON; keep its key order stable."""
    _run_wrapper(
        tmp_path,
        fake_ydl,
        download_subtitles=True,
        download_metadata=True,
        download_comments=True,
        video_container="mp4",
        speed_limit=100,
    )
    keys = [k for k in fake_ydl.runs[0]["params"]]
    assert keys == [
        "format",
        "outtmpl",
        "progress_hooks",
        "quiet",
        "no_warnings",
        "windowsfilenames",
        "trim_file_name",
        "ignoreerrors",
        "noplaylist",
        "nooverwrites",
        "ffmpeg_location",
        "js_runtimes",
        "merge_output_format",
        "ratelimit",
        "writethumbnail",
        "writesubtitles",
        "writeautomaticsub",
        "subtitleslangs",
        "subtitlesformat",
        "sleep_interval_subtitles",
        "writeinfojson",
        "clean_infojson",
        "writedescription",
        "getcomments",
        "sleep_interval_requests",
        # Changed in 0.5.0: always last (it was where metadata put it).
        "postprocessors",
        "logger",
    ]


# ---------- result reporting ----------


def test_failure_when_nothing_is_written(tmp_path, fake_ydl):
    def extract(ydl, url):
        ydl.params["logger"].error("ERROR: Requested format is not available")
        return None

    fake_ydl.extract = staticmethod(extract)
    snap = _run_wrapper(tmp_path, fake_ydl, download_thumbnail=False)
    assert snap["ok"] is False
    assert snap["last_output_files"] == []
    assert snap["last_title"] is None
    assert snap["last_error"] == "yt-dlp finished without writing a file: ERROR: Requested format is not available"


def test_failure_without_logged_error(tmp_path, fake_ydl):
    fake_ydl.extract = staticmethod(lambda ydl, url: {"title": "X", "requested_downloads": []})
    snap = _run_wrapper(tmp_path, fake_ydl, download_thumbnail=False)
    assert snap["ok"] is False
    assert snap["last_error"] == "yt-dlp finished without writing a file: no error was reported"


def test_failure_when_extract_raises(tmp_path, fake_ydl):
    def extract(ydl, url):
        raise ValueError("boom")

    fake_ydl.extract = staticmethod(extract)
    wrapper = mod.YtDlpWrapper()
    ok = _call_download(wrapper, url=URL, output_dir=str(tmp_path), format_string="best")
    assert ok is False
    assert wrapper.last_error == "boom"
    assert wrapper._last_error_type == "ValueError"
    assert wrapper.last_output_files == []


def test_cancel_during_download_returns_false(tmp_path, fake_ydl):
    wrapper = mod.YtDlpWrapper()

    def extract(ydl, url):
        wrapper.cancel_download()
        return _write_output(ydl)

    fake_ydl.extract = staticmethod(extract)
    ok = _call_download(wrapper, url=URL, output_dir=str(tmp_path), format_string="best")
    assert ok is False
    assert wrapper.last_output_files == []
    assert wrapper.last_title is None
    assert wrapper.last_error is None


def test_cancel_stops_at_the_next_progress_report(tmp_path, fake_ydl):
    """The progress hook ends a cancelled download at once, without an error text."""
    wrapper = mod.YtDlpWrapper()
    reached_after_cancel = []

    def extract(ydl, url):
        wrapper._progress_hook({"status": "downloading"})  # before the cancel: fine
        wrapper.cancel_download()
        wrapper._progress_hook({"status": "downloading"})  # raises DownloadCancelled
        reached_after_cancel.append(True)
        return _write_output(ydl)

    fake_ydl.extract = staticmethod(extract)
    ok = _call_download(wrapper, url=URL, output_dir=str(tmp_path), format_string="best")
    assert ok is False
    assert reached_after_cancel == []
    assert wrapper.last_error is None
    assert wrapper.last_output_files == []


def test_cancel_before_call_is_reset(tmp_path, fake_ydl):
    """download() clears an earlier cancel request and runs."""
    wrapper = mod.YtDlpWrapper()
    wrapper.cancel_download()
    ok = _call_download(wrapper, url=URL, output_dir=str(tmp_path), format_string="best")
    assert ok is True


def test_non_string_title_gives_none(tmp_path, fake_ydl):
    fake_ydl.extract = staticmethod(lambda ydl, url: _write_output(ydl, info={"title": 42}))
    snap = _run_wrapper(tmp_path, fake_ydl, download_thumbnail=False)
    assert snap["ok"] is True
    assert snap["last_title"] is None


def test_all_existing_output_files_are_reported(tmp_path, fake_ydl):
    def extract(ydl, url):
        info = _write_output(ydl, name="a.mp4")
        second = _write_output(ydl, name="b.mp4")
        missing = {"filepath": os.path.join(str(tmp_path), "gone.mp4")}
        info["requested_downloads"] += second["requested_downloads"] + [missing]
        return info

    fake_ydl.extract = staticmethod(extract)
    snap = _run_wrapper(tmp_path, fake_ydl, download_thumbnail=False)
    assert snap["last_output_files"] == [OUT + "/a.mp4", OUT + "/b.mp4"]


# ---------- metadata and comments side files ----------

_INFO_JSON = {
    "title": "Clip",
    "uploader": "Uploader",
    "channel": "Channel",
    "channel_id": "UC123",
    "id": "abc123",
    "webpage_url": URL,
    "upload_date": "20050423",
    "duration": 3725,
    "view_count": 1234567,
    "like_count": 890,
    "comment_count": 2,
    "width": 1280,
    "height": 720,
    "fps": 30,
    "format": "22 - 1280x720",
    "vcodec": "avc1",
    "acodec": "mp4a",
    "categories": ["Music", "Comedy"],
    "tags": ["a", "b", "c", "d", "e"],
    "thumbnail": "https://example.com/t.jpg",
    "comments": [
        {"author": "Ann", "text": "First!", "like_count": 1200, "timestamp": 0},
        {"author": "Bob", "text": "Nice", "like_count": 0, "timestamp": 86400},
    ],
}

_METADATA_TXT = """\
================================================================================
VIDEO METADATA
================================================================================

[ESSENTIAL INFORMATION]
Title: Clip
Uploader: Uploader
Channel: Channel
Channel ID: UC123
Video ID: abc123
URL: https://www.youtube.com/watch?v=abc123

[UPLOAD DATE]
April 23, 2005

[DURATION]
1h 2m 5s

[STATISTICS]
Views: 1,234,567
Likes: 890
Comments: 2

[VIDEO QUALITY]
Resolution: 1280x720
FPS: 30
Format: 22 - 1280x720
Video Codec: avc1
Audio Codec: mp4a

[CATEGORIES]
Music, Comedy

[TAGS]
a, b, c, d
e

[THUMBNAIL URL]
https://example.com/t.jpg

================================================================================
End of Metadata
================================================================================
"""

_COMMENTS_TXT = """\
================================================================================
VIDEO COMMENTS
================================================================================

Video Title: Clip
Total Comments: 2
================================================================================

[Comment #1]
Author: Ann
Likes: 1,200

First!
--------------------------------------------------------------------------------

[Comment #2]
Author: Bob
Date: 1970-01-02 00:00:00

Nice
--------------------------------------------------------------------------------

"""


@pytest.fixture
def utc(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is not available on this platform")
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _extract_with_sidecars(info=_INFO_JSON):
    def extract(ydl, url):
        folder = os.path.dirname(ydl.params["outtmpl"])
        base = os.path.join(folder, "Clip_720p")
        with open(base + ".info.json", "w", encoding="utf-8") as f:
            json.dump(info, f)
        with open(base + ".description", "w", encoding="utf-8") as f:
            f.write("The description")
        return _write_output(ydl)

    return staticmethod(extract)


def test_metadata_side_files(tmp_path, fake_ydl, utc):
    fake_ydl.extract = _extract_with_sidecars()
    snap = _run_wrapper(tmp_path, fake_ydl, download_metadata=True, download_thumbnail=False)
    assert snap["ok"] is True
    # Fixed in 0.5.0: up to 0.4.1 the base name came from
    # splitext("x.info.json"), so it kept ".info" ("Clip_720p.info_metadata.txt")
    # and the ".description" file was never renamed.
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "Clip_720p.info.json",
        "Clip_720p.mp4",
        "Clip_720p_description.txt",
        "Clip_720p_metadata.txt",
    ]
    assert (tmp_path / "Clip_720p_metadata.txt").read_text(encoding="utf-8") == _METADATA_TXT
    assert (tmp_path / "Clip_720p_description.txt").read_text(encoding="utf-8") == "The description"
    assert (tmp_path / "Clip_720p.info.json").read_text(encoding="utf-8") == json.dumps(
        _INFO_JSON, indent=2, ensure_ascii=False
    )


def test_metadata_side_files_minimal_info(tmp_path, fake_ydl, utc):
    """Missing fields print N/A; empty sections are left out."""
    fake_ydl.extract = _extract_with_sidecars({"upload_date": "2005"})
    _run_wrapper(tmp_path, fake_ydl, download_metadata=True, download_thumbnail=False)
    text = (tmp_path / "Clip_720p_metadata.txt").read_text(encoding="utf-8")
    assert text == (
        "=" * 80 + "\nVIDEO METADATA\n" + "=" * 80 + "\n\n"
        "[ESSENTIAL INFORMATION]\nTitle: N/A\nUploader: N/A\nChannel: N/A\nChannel ID: N/A\n"
        "Video ID: N/A\nURL: N/A\n\n"
        "[STATISTICS]\n\n"
        "[VIDEO QUALITY]\nResolution: N/AxN/A\nFPS: N/A\nFormat: N/A\nVideo Codec: N/A\nAudio Codec: N/A\n\n"
        + "=" * 80
        + "\nEnd of Metadata\n"
        + "=" * 80
        + "\n"
    )


def test_metadata_bad_upload_date_is_written_raw(tmp_path, fake_ydl, utc):
    fake_ydl.extract = _extract_with_sidecars({"upload_date": "2005ABCD", "duration": 59})
    _run_wrapper(tmp_path, fake_ydl, download_metadata=True, download_thumbnail=False)
    text = (tmp_path / "Clip_720p_metadata.txt").read_text(encoding="utf-8")
    assert "[UPLOAD DATE]\n2005ABCD\n\n" in text
    assert "[DURATION]\n0m 59s\n\n" in text


def test_comments_side_file_removes_json(tmp_path, fake_ydl, utc):
    fake_ydl.extract = _extract_with_sidecars()
    snap = _run_wrapper(tmp_path, fake_ydl, download_comments=True, download_thumbnail=False)
    assert snap["ok"] is True
    # Fixed in 0.5.0: was "Clip_720p.info Comments.txt".
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "Clip_720p Comments.txt",
        "Clip_720p.description",
        "Clip_720p.mp4",
    ]
    assert (tmp_path / "Clip_720p Comments.txt").read_text(encoding="utf-8") == _COMMENTS_TXT


def test_comments_and_metadata_keep_json(tmp_path, fake_ydl, utc):
    fake_ydl.extract = _extract_with_sidecars()
    _run_wrapper(tmp_path, fake_ydl, download_comments=True, download_metadata=True, download_thumbnail=False)
    # Fixed in 0.5.0: base names without ".info", description renamed.
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "Clip_720p Comments.txt",
        "Clip_720p.info.json",
        "Clip_720p.mp4",
        "Clip_720p_description.txt",
        "Clip_720p_metadata.txt",
    ]


def test_comments_none_found_removes_temporary_json(tmp_path, fake_ydl, utc):
    # Fixed with the site-gaps fix: the JSON was kept when there were no
    # comments (X and Facebook give none), although only comments were asked for.
    fake_ydl.extract = _extract_with_sidecars({"title": "Clip", "comments": []})
    _run_wrapper(tmp_path, fake_ydl, download_comments=True, download_thumbnail=False)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "Clip_720p.description",
        "Clip_720p.mp4",
    ]


def test_comments_none_found_keeps_json_with_metadata(tmp_path, fake_ydl, utc):
    fake_ydl.extract = _extract_with_sidecars({"title": "Clip", "comments": []})
    _run_wrapper(tmp_path, fake_ydl, download_comments=True, download_metadata=True, download_thumbnail=False)
    assert (tmp_path / "Clip_720p.info.json").exists()
    assert not (tmp_path / "Clip_720p Comments.txt").exists()


def test_side_files_without_info_json_still_succeed(tmp_path, fake_ydl):
    snap = _run_wrapper(tmp_path, fake_ydl, download_comments=True, download_metadata=True, download_thumbnail=False)
    assert snap["ok"] is True
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Clip_720p.mp4"]


def test_broken_info_json_does_not_fail_download(tmp_path, fake_ydl):
    def extract(ydl, url):
        (tmp_path / "Clip_720p.info.json").write_text("{not json", encoding="utf-8")
        return _write_output(ydl)

    fake_ydl.extract = staticmethod(extract)
    snap = _run_wrapper(tmp_path, fake_ydl, download_comments=True, download_metadata=True, download_thumbnail=False)
    assert snap["ok"] is True


# ---------- the worker: quality presets and task fields ----------


@pytest.fixture
def no_sound(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "winsound", None)
    from PySide6.QtWidgets import QApplication

    monkeypatch.setattr(QApplication, "beep", staticmethod(lambda: None))


def _run_worker(tmp_path, fake, **task_fields):
    task = DownloadTask(url=URL, output_directory=str(tmp_path), **task_fields)
    worker = DownloadWorker(task)
    worker.run()
    # Run 0 is get_video_info, run 1 is the download.
    probe, run = fake.runs
    assert probe["params"]["skip_download"] is True
    return task, worker, _snapshot(worker.wrapper, run, task.status == TaskStatus.COMPLETED, str(tmp_path))


# Fixed with the site-gaps fix: "<=?" accepts formats without a height, and the
# last two choices take the smallest format instead of failing.
_VIDEO_PRESET_FORMATS = {
    "Best Quality": "bestvideo+bestaudio/best",
    "8K (4320p)": _capped(4320),
    "4K (2160p)": _capped(2160),
    "2K (1440p)": _capped(1440),
    "1080p (Full HD)": _capped(1080),
    "720p (HD)": _capped(720),
    "480p (SD)": _capped(480),
    "360p": _capped(360),
}
_AUDIO_PRESET_QUALITY = {
    "Best Quality": "0",
    "Audio 320kbps": "320",
    "Audio 256kbps": "256",
    "Audio 192kbps": "192",
    "Audio 128kbps": "128",
}


def test_presets_cover_all_quality_names():
    assert set(_VIDEO_PRESET_FORMATS) | set(_AUDIO_PRESET_QUALITY) == set(QUALITY_NAMES)


@pytest.mark.parametrize("quality", list(_VIDEO_PRESET_FORMATS))
def test_worker_video_presets(quality, tmp_path, fake_ydl, no_sound):
    task, _, snap = _run_worker(tmp_path, fake_ydl, quality=quality)
    # DownloadTask defaults: thumbnail on, container auto, numbering on.
    assert snap["ydl_opts"] == {
        **_BASE,
        "format": _VIDEO_PRESET_FORMATS[quality],
        "writethumbnail": True,
        "postprocessors": [_THUMB_PP],
    }
    assert snap["added_pps"] == _VIDEO_NUMBERING
    assert task.status == TaskStatus.COMPLETED
    assert task.filename == "Clip_720p.mp4"
    assert task.title == "Clip"


@pytest.mark.parametrize("quality", list(_AUDIO_PRESET_QUALITY))
def test_worker_audio_presets(quality, tmp_path, fake_ydl, no_sound):
    task, _, snap = _run_worker(tmp_path, fake_ydl, quality=quality, audio_only=True, audio_format="opus")
    assert snap["ydl_opts"] == {
        **_AUDIO_BASE,
        "outtmpl": _audio_tmpl("opus", _AUDIO_PRESET_QUALITY[quality]),
        "writethumbnail": True,
        "postprocessors": [_audio_pp("opus", _AUDIO_PRESET_QUALITY[quality]), _THUMB_PP],
    }
    assert snap["added_pps"] == _audio_numbering("opus", _AUDIO_PRESET_QUALITY[quality])


def test_worker_passes_every_task_field(tmp_path, fake_ydl, no_sound):
    task, _, snap = _run_worker(
        tmp_path,
        fake_ydl,
        quality="720p (HD)",
        download_thumbnail=False,
        download_subtitles=True,
        subtitle_languages="fr",
        selected_subtitles=["en", "he"],
        speed_limit=64,
        video_container="mkv",
        download_metadata=False,
        download_comments=True,
        auto_number_duplicates=False,
    )
    assert snap["ydl_opts"] == {
        **_BASE,
        **_SUBS,
        "format": _VIDEO_PRESET_FORMATS["720p (HD)"],
        "merge_output_format": "mkv",
        "ratelimit": 64 * 1024,
        "subtitleslangs": ["en", "he"],
        "getcomments": True,
        "writeinfojson": True,
        "sleep_interval_requests": 1,
        "postprocessors": [_EMBED_SUBS_PP],
    }
    assert snap["added_pps"] == []
    assert snap["subtitles_non_fatal"] is True
    assert task.status == TaskStatus.COMPLETED


def test_worker_reports_failure(tmp_path, fake_ydl, no_sound):
    fake_ydl.extract = staticmethod(lambda ydl, url: None)
    task = DownloadTask(url=URL, output_directory=str(tmp_path), quality="Best Quality")
    failed = []
    worker = DownloadWorker(task)
    worker.download_failed.connect(failed.append)
    worker.run()
    assert task.status == TaskStatus.ERROR
    assert task.error_message == "Download failed"
    assert failed == ["Download failed"]
    assert worker.wrapper.last_error == "yt-dlp finished without writing a file: no error was reported"


# ---------- automatic folders and cookie hooks ----------

_AUTO_FIELD = "%(studio_auto_folder|Unknown)s"


def _write_flat_output(tmp_path, name):
    """An extract function that writes its file next to the (not real) folder field."""

    def extract(ydl, url):
        path = os.path.join(str(tmp_path), name)
        with open(path, "w", encoding="utf-8") as f:
            f.write("data")
        return {"id": "abc123", "title": "Clip", "requested_downloads": [{"filepath": path}]}

    return staticmethod(extract)


@pytest.mark.parametrize("mode", ["site", "channel", "date"])
def test_auto_folder_modes_put_the_field_into_the_template(mode, tmp_path, fake_ydl):
    """Every mode adds the same folder field; the mode only changes the hook."""
    fake_ydl.extract = _write_flat_output(tmp_path, "Clip_720p.mp4")
    snap = _run_wrapper(tmp_path, fake_ydl, auto_folder=mode, download_thumbnail=False)
    template = OUT + "/" + _AUTO_FIELD + "/%(title).150s%(height&_{}p|)s.%(ext)s"
    assert snap["ydl_opts"] == {**_BASE, "outtmpl": template}
    assert snap["added_pps"] == _numbering(template)


@pytest.mark.parametrize("mode", ["off", "nope"])
def test_auto_folder_off_and_unknown_mode_leave_the_template_alone(mode, tmp_path, fake_ydl):
    snap = _run_wrapper(tmp_path, fake_ydl, auto_folder=mode, download_thumbnail=False)
    assert snap["ydl_opts"] == dict(_BASE)


def test_auto_folder_installs_the_item_hook_only_when_on(tmp_path, fake_ydl):
    fake_ydl.extract = _write_flat_output(tmp_path, "Clip_720p.mp4")
    _run_wrapper(tmp_path, fake_ydl, auto_folder="channel", download_thumbnail=False)
    assert "process_ie_result" in vars(fake_ydl.runs[0]["ydl"])
    fake_ydl.runs = []
    fake_ydl.extract = staticmethod(lambda ydl, url: _write_output(ydl))
    _run_wrapper(tmp_path, fake_ydl, download_thumbnail=False)
    assert "process_ie_result" not in vars(fake_ydl.runs[0]["ydl"])


def test_auto_folder_with_audio_and_a_file_name_preset(tmp_path, fake_ydl):
    fake_ydl.extract = _write_flat_output(tmp_path, "Clip.mp3")
    snap = _run_wrapper(
        tmp_path,
        fake_ydl,
        auto_folder="date",
        audio_only=True,
        filename_preset="uploader_title",
        download_thumbnail=False,
    )
    template = OUT + "/" + _AUTO_FIELD + "/%(uploader)s - %(title).150s.%(ext)s"
    assert snap["ydl_opts"]["outtmpl"] == template
    assert snap["added_pps"] == _numbering(template, "mp3")


def test_cookies_with_info_json_add_the_cookie_strip_step_before_download(tmp_path, fake_ydl):
    """Cookies plus a saved info file add one more post-processor, at before_dl."""
    wrapper = mod.YtDlpWrapper()
    _call_download(
        wrapper,
        url=URL,
        output_dir=str(tmp_path),
        format_string="best",
        cookies_browser="firefox",
        download_comments=True,
        download_thumbnail=False,
    )
    (run,) = fake_ydl.runs
    steps = [(type(pp).__name__, when) for pp, when in run["ydl"].added]
    assert steps == [
        ("_StripInfoJsonCookiesPP", "before_dl"),
        ("_DuplicateNumberingPP", "video"),
        ("_RestoreTemplatePP", "after_video"),
    ]
    assert run["params"]["cookiesfrombrowser"] == ("firefox", None, None, None)


def test_cookies_without_info_json_add_no_strip_step(tmp_path, fake_ydl):
    wrapper = mod.YtDlpWrapper()
    _call_download(wrapper, url=URL, output_dir=str(tmp_path), format_string="best", cookies_browser="firefox")
    (run,) = fake_ydl.runs
    assert [type(pp).__name__ for pp, _ in run["ydl"].added] == [
        "_DuplicateNumberingPP",
        "_RestoreTemplatePP",
    ]


def test_secrets_are_not_in_the_logged_options(tmp_path, fake_ydl, caplog):
    caplog.set_level("DEBUG")
    wrapper = mod.YtDlpWrapper()
    _call_download(
        wrapper,
        url=URL,
        output_dir=str(tmp_path),
        format_string="best",
        proxy="http://user:pw-Zq81@proxy.example.net:8080",
        cookies_browser="chrome",
        cookies_profile="Private Profile",
    )
    assert "proxy.example.net" in caplog.text
    assert "pw-Zq81" not in caplog.text
    assert "Private Profile" not in caplog.text


# ---------- the whole chain: saved settings + task -> yt-dlp options ----------


@pytest.fixture
def prefs(monkeypatch):
    """Publish advanced settings for one test; the old ones come back after it."""
    from src.backend import download_preferences as dp

    monkeypatch.setattr(dp, "_current", dp._current)

    def publish(**values):
        dp.set_download_preferences(dp.DownloadPreferences(**values))

    return publish


def test_worker_applies_the_advanced_settings(tmp_path, fake_ydl, no_sound, prefs):
    prefs(
        proxy=_PROXY,
        cookies_browser="firefox",
        cookies_profile="Work",
        video_codec="vp9",
        audio_codec="opus",
        filename_preset="date_title",
    )
    task, _, snap = _run_worker(tmp_path, fake_ydl, quality="1080p (Full HD)", download_thumbnail=False)
    assert snap["ydl_opts"] == {
        **_BASE,
        "outtmpl": _DATE_TEMPLATE,
        "format": _VIDEO_PRESET_FORMATS["1080p (Full HD)"],
        "format_sort": ["vcodec:vp9", "acodec:opus"],
        "proxy": _PROXY,
        "cookiesfrombrowser": ("firefox", "Work", None, None),
    }
    assert snap["added_pps"] == _numbering(_DATE_TEMPLATE)
    # The info look-up goes through the same proxy and cookies.
    probe = fake_ydl.runs[0]["params"]
    assert probe["proxy"] == _PROXY
    assert probe["cookiesfrombrowser"] == ("firefox", "Work", None, None)
    assert task.status == TaskStatus.COMPLETED


def test_worker_custom_format_wins_over_the_quality_choice(tmp_path, fake_ydl, no_sound, prefs):
    prefs(custom_format="bv*[height<=480]+ba/b", video_codec="av1")
    _, _, snap = _run_worker(tmp_path, fake_ydl, quality="4K (2160p)", download_thumbnail=False)
    assert snap["ydl_opts"] == {**_BASE, "format": "bv*[height<=480]+ba/b"}


def test_worker_custom_file_name_with_audio(tmp_path, fake_ydl, no_sound, prefs):
    prefs(filename_preset="custom", custom_filename_template="%(id)s - %(title).100s.%(ext)s")
    _, _, snap = _run_worker(
        tmp_path, fake_ydl, quality="Audio 128kbps", audio_only=True, audio_format="m4a", download_thumbnail=False
    )
    assert snap["ydl_opts"] == {
        **_AUDIO_BASE,
        "outtmpl": _CUSTOM_TEMPLATE,
        "postprocessors": [_audio_pp("m4a", "128")],
    }
    assert snap["added_pps"] == _numbering(_CUSTOM_TEMPLATE, "m4a")


def test_worker_default_settings_add_no_network_or_format_options(tmp_path, fake_ydl, no_sound, prefs):
    prefs()
    _, _, snap = _run_worker(tmp_path, fake_ydl, quality="Best Quality", download_thumbnail=False)
    assert snap["ydl_opts"] == dict(_BASE)
    for key in ("proxy", "cookiesfrombrowser", "format_sort"):
        assert key not in fake_ydl.runs[0]["params"]
