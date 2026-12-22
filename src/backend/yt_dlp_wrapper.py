"""
yt-dlp wrapper for YT-DLP Studio.

This module provides a wrapper interface to the yt-dlp library.
It handles video information extraction and downloading.
"""

import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..models.video_info import VideoInfo
from ..utils.logger import get_logger
from ..utils.photo_posts import image_item_update, is_image_item, needs_twitter_photos, supports_photo_posts
from ..utils.translations import tr
from .download_options import (
    AUTO_FOLDER_DATE,
    AUTO_FOLDER_DOWNLOAD_DATE_TEMPLATE,
    AUTO_FOLDER_FALLBACK,
    AUTO_FOLDER_INFO_KEY,
    AUTO_FOLDER_SITE,
    AUTO_FOLDER_TEMPLATES,
    LIVE_WAIT_RETRY_SECONDS,
    DownloadOptions,
    build_ydl_opts,
    mask_proxy_url,
    redact_ydl_opts,
    safe_folder_name,
    site_folder_name,
    supports_live_from_start,
)
from .download_preferences import DownloadPreferences, explain_download_error, get_download_preferences
from .live_recording import (
    LiveSession,
    bind_session,
    finalize_part_file,
    install_process_tracker,
    wait_plan,
)
from .side_files import iter_downloads, write_side_files
from .subtitle_report import subtitle_notices
from .twitter_photos import make_twitter_photo_ie

logger = get_logger()

# Add vendored yt_dlp_engine to Python path
# This allows us to import the bundled yt-dlp.
# In a PyInstaller bundle the engine is extracted to <_MEIPASS>/yt_dlp_engine
# (see packaging/build.spec datas); running from source it lives at
# <project_root>/vendor/yt_dlp_engine.
# Project root is resolved unconditionally. A source run keeps an
# auto-installed Deno in <project_root>/deno/ (see _get_deno_location). A
# frozen build that does not bundle Deno (the Linux build) downloads it to
# the app data folder instead, never next to the executable.
_current_dir = Path(__file__).resolve().parent
_project_root = _current_dir.parent.parent

if getattr(sys, "frozen", False):
    _bundle_dir = getattr(sys, "_MEIPASS", None)
    _engine_path = Path(_bundle_dir) / "yt_dlp_engine" if _bundle_dir else None
else:
    _engine_path = _project_root / "vendor" / "yt_dlp_engine"

if _engine_path is not None and str(_engine_path) not in sys.path:
    sys.path.insert(0, str(_engine_path))
    logger.debug(f"Added yt_dlp_engine to path: {_engine_path}")

# Now import yt_dlp
try:
    from yt_dlp import YoutubeDL
    from yt_dlp import version as ytdlp_version
    from yt_dlp.downloader import external as _external_downloader
    from yt_dlp.postprocessor import EmbedThumbnailPP, FFmpegEmbedSubtitlePP, FFmpegExtractAudioPP, FFmpegMetadataPP
    from yt_dlp.postprocessor.common import PostProcessor
    from yt_dlp.postprocessor.ffmpeg import ACODECS
    from yt_dlp.utils import DownloadCancelled, ReExtractInfo, replace_extension

    logger.info(f"yt-dlp imported successfully. Version: {ytdlp_version.__version__}")
except ImportError as e:
    logger.exception("Failed to import yt-dlp")
    raise ImportError("Could not import yt-dlp. Please ensure yt_dlp_engine is properly set up.") from e


# Browser impersonation is deliberately not used. yt-dlp implements it through
# curl_cffi, which this project does not ship (see the curl_cffi entry in the
# 0.2.1 CHANGELOG and the `excludes` list in packaging/build*.spec). YouTube
# rate limits are handled instead by sleep_interval_subtitles,
# sleep_interval_requests and _make_subtitles_non_fatal below.


# yt-dlp warnings that are expected in this app and harmless. They go to the
# log at DEBUG instead of WARNING. Each entry is a stable substring of one
# yt-dlp message, so other warnings are not affected.
_QUIET_WARNING_MARKERS = (
    # Some extractors ask for impersonation. It needs curl_cffi, which is not
    # shipped (see the note above), so yt-dlp warns on every such download.
    # Downloads still work without it. Full message: "The extractor specified
    # to use impersonation for this download, but no impersonate target is
    # available. ..."
    "no impersonate target is available",
)

# On sites that download photos, a photo item has no formats by design (see
# utils/photo_posts.py), and yt-dlp warns about it for each item. The text is
# still kept as the reason if nothing at all was downloaded.
_PHOTO_SITE_QUIET_MARKERS = (
    "No video formats found",
    "Requested format is not available",
)

# Secrets and the log: yt-dlp writes request headers (cookies included) and
# its debug lines (for example the path of a browser's cookie database) only
# when "verbose" or "print_traffic" is set. The app sets neither. Its own
# option dump goes through redact_ydl_opts, which masks the proxy password
# and keeps only the browser name of the cookie source.


class _YtDlpLogBridge:
    """Route yt-dlp's own messages into the app log.

    Without a ``logger`` option yt-dlp prints to stdout/stderr, which the
    windowed EXE discards, so yt-dlp's errors never reached the log file.
    The last error is kept so a failed download can show the real reason.
    """

    def __init__(self, photo_site: bool = False, cancel_check: Callable[[], None] | None = None) -> None:
        self.last_error: str | None = None
        self.last_warning: str | None = None
        self._quiet_markers = _QUIET_WARNING_MARKERS + (_PHOTO_SITE_QUIET_MARKERS if photo_site else ())
        # Called on every yt-dlp message. It raises DownloadCancelled when the
        # user cancelled while yt-dlp still reads page data, because no
        # progress hook runs in that phase.
        self._cancel_check = cancel_check

    def debug(self, msg: str) -> None:
        # yt-dlp sends both debug and ordinary progress lines here; keep them
        # below INFO so download progress does not flood the log file.
        logger.debug(msg)
        if self._cancel_check:
            self._cancel_check()

    def info(self, msg: str) -> None:
        logger.debug(msg)
        if self._cancel_check:
            self._cancel_check()

    def warning(self, msg: str) -> None:
        self.last_warning = msg
        if any(marker in msg for marker in self._quiet_markers):
            logger.debug(f"yt-dlp: {msg}")
            return
        logger.warning(f"yt-dlp: {msg}")

    def error(self, msg: str) -> None:
        self.last_error = msg
        logger.error(f"yt-dlp: {msg}")


def _existing_output_files(info_dict: dict | None) -> list[str]:
    """Return the final files yt-dlp reports writing that exist on disk.

    With ``ignoreerrors='only_download'`` a failed download does not raise:
    ``extract_info`` returns ``None`` (or an entry without output), so the
    only reliable success signal is the output file itself. ``filepath`` in
    ``requested_downloads`` is the post-processed path (merged .mp4,
    converted .mp3). A post with several videos (an Instagram carousel, an X
    post with up to four videos) is a playlist result, which keeps
    ``requested_downloads`` in each of its ``entries``.
    """
    paths = (d.get("filepath") for d in iter_downloads(info_dict))
    return list(dict.fromkeys(p for p in paths if p and os.path.exists(p)))


def _make_subtitles_non_fatal(ydl: "YoutubeDL") -> None:
    """Patch a YoutubeDL instance so subtitle download failures cannot abort the video.

    yt-dlp's ``_write_subtitles`` raises ``DownloadError`` whenever a subtitle HTTP
    request fails (e.g. HTTP 429 from YouTube's per-IP rate limiter). With
    ``ignoreerrors='only_download'`` this still propagates and aborts the whole
    video. Setting ``ignoreerrors=True`` would silence the subtitle error but
    also mask real video download errors, which we want to surface.

    This wraps the instance method so a subtitle failure becomes a warning,
    returns ``[]``, and lets the video download proceed.
    """
    _original_write_subtitles = ydl._write_subtitles

    def _safe_write_subtitles(info_dict, filename):
        try:
            return _original_write_subtitles(info_dict, filename)
        except Exception as e:
            ydl.report_warning(f"Subtitle download failed ({e}); continuing without subtitles.")
            return []

    ydl._write_subtitles = _safe_write_subtitles


# ---------- auto-numbering of duplicate output files ----------
#
# yt-dlp has no auto-numbering of its own. When the setting is on, the
# wrapper picks the final file name itself, just before yt-dlp computes its
# output path, and switches the output template for that one download to
# "<name> (1).%(ext)s", "<name> (2).%(ext)s" and so on.
#
# Paths that a running download in this process has chosen are reserved, so
# two queue workers that download the same video at the same moment get two
# different names. The check is not atomic against other processes: a second
# app instance can still pick the same name in the same instant.

_EXT_FIELD = ".%(ext)s"
_MAX_DUPLICATE_NUMBER = 9999


_reserved_outputs_lock = threading.Lock()
_reserved_outputs: set[str] = set()


def _output_key(path: str) -> str:
    """Normalise a path for the reservation set (case-insensitive on Windows)."""
    return os.path.normcase(os.path.abspath(path))


def _numbered_template(template: str, number: int) -> str:
    """Return ``template`` with `` (number)`` added before the extension field.

    Only the literal suffix is added. The title and the other fields stay
    template fields, so yt-dlp still fills and sanitises them (including
    ``windowsfilenames``) exactly as for the plain name. The suffix holds no
    ``%`` or ``$``, so it needs no escaping.
    """
    if number <= 0 or not template.endswith(_EXT_FIELD):
        return template
    return f"{template[: -len(_EXT_FIELD)]} ({number}){_EXT_FIELD}"


def _final_extension(info: dict[str, Any], audio_format: str | None) -> str | None:
    """Extension of the file the user ends up with.

    For a merged video, ``info['ext']`` already holds the merge container
    (``merge_output_format`` or the compatible one yt-dlp picked). Audio
    extraction then renames the file to the codec's extension (``vorbis``
    gives ``.ogg``, ``m4a`` gives ``.m4a``), see ``ACODECS`` in yt-dlp.
    """
    if audio_format:
        codec = ACODECS.get(audio_format)
        if codec:
            return codec[0]
    return info.get("ext")


def _reserve_output_template(
    ydl: Any, info: dict[str, Any], template: str, audio_format: str | None
) -> tuple[str, str] | None:
    """Pick the first free output template for ``info`` and reserve its path.

    The candidate names come from ``ydl.prepare_filename``, so the check uses
    the sanitised path yt-dlp will really write, with the final extension.

    Returns:
        ``(template, final_path)``, or None if no name could be computed.
    """
    ext = info.get("ext")
    final_ext = _final_extension(info, audio_format)
    with _reserved_outputs_lock:
        for number in range(_MAX_DUPLICATE_NUMBER + 1):
            candidate = _numbered_template(template, number)
            if number and candidate == template:
                return None  # template cannot be numbered
            filename = ydl.prepare_filename(info, outtmpl=candidate)
            if not filename:
                return None
            if final_ext and ext and final_ext != ext:
                filename = replace_extension(filename, final_ext, ext)
            key = _output_key(filename)
            if key in _reserved_outputs or os.path.exists(filename):
                continue
            _reserved_outputs.add(key)
            return candidate, filename
    return None


def _release_outputs(keys: list[str]) -> None:
    """Drop reservations made by ``_reserve_output_template``."""
    with _reserved_outputs_lock:
        for key in keys:
            _reserved_outputs.discard(key)
    keys.clear()


class _DuplicateNumberingPP(PostProcessor):
    """Set a numbered output template when the final file already exists.

    Registered at yt-dlp's ``video`` stage, which runs in ``process_info``
    after format selection and just before yt-dlp computes the output path.
    So the temporary files (``.part``, ``.fNNN``), the thumbnail, the
    subtitles and the post-processors all use the chosen name.
    """

    def __init__(
        self,
        downloader: Any,
        template: str,
        audio_format: str | None,
        reserved: list[str],
        image_template: str | None = None,
    ):
        super().__init__(downloader)
        self._template = template
        self._audio_format = audio_format
        self._reserved = reserved
        # Template for a photo item (a photo has no quality, and audio
        # extraction does not apply to it).
        self._image_template = image_template

    def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        ydl = self._downloader
        is_image = is_image_item(info)
        base = self._image_template if is_image and self._image_template else self._template
        audio_format = None if is_image else self._audio_format
        template = base
        try:
            choice = _reserve_output_template(ydl, info, base, audio_format)
        except Exception:
            # Fall back to the plain name. nooverwrites makes yt-dlp skip an
            # existing file instead of replacing it.
            logger.exception("Could not pick a numbered file name; using the plain name")
            choice = None
        if choice:
            template, final_path = choice
            self._reserved.append(_output_key(final_path))
            if template != base:
                logger.info(f"✓ File exists, saving as: {os.path.basename(final_path)}")
        ydl.params["outtmpl"]["default"] = template
        return [], info


class _ImageItemPP(PostProcessor):
    """Turn a photo item into a plain download of its largest image.

    Registered at yt-dlp's ``video`` stage, before the numbering. An item
    with no formats but with thumbnails gets the image as its file URL, so
    yt-dlp's downloader fetches it (proxy, cookies and headers apply). Other
    items pass unchanged. The file name template of a photo has no quality.
    """

    def __init__(self, downloader: Any, image_template: str):
        super().__init__(downloader)
        self._image_template = image_template

    def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        update = image_item_update(info)
        if update:
            info.update(update)
            self._downloader.params["outtmpl"]["default"] = self._image_template
            logger.info(f"✓ Photo item {info.get('id')}: downloading the image ({update.get('ext')})")
        return [], info


class _RestoreTemplatePP(_DuplicateNumberingPP):
    """Put the plain output template back when an item is finished.

    ``_DuplicateNumberingPP`` sets a numbered template for one item. Without
    this reset, the next file that yt-dlp names (for example the JSON of the
    whole post, written after the last item) would carry the number of the
    last item. Registered at yt-dlp's ``after_video`` stage.
    """

    def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        self._downloader.params["outtmpl"]["default"] = self._template
        return [], info


def _drop_cookie_fields(value: Any) -> tuple[Any, bool]:
    """Return ``value`` without any ``"cookies"`` keys, and whether one was found."""
    if isinstance(value, dict):
        found = "cookies" in value
        cleaned = {}
        for key, item in value.items():
            if key == "cookies":
                continue
            cleaned[key], item_found = _drop_cookie_fields(item)
            found = found or item_found
        return cleaned, found
    if isinstance(value, list):
        results = [_drop_cookie_fields(item) for item in value]
        return [item for item, _ in results], any(found for _, found in results)
    return value, False


def strip_cookies_from_info_json(path: str) -> bool:
    """Remove every ``"cookies"`` field from the info JSON at ``path``.

    Returns:
        True if the file held cookies and was rewritten.
    """
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    cleaned, found = _drop_cookie_fields(data)
    if found:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cleaned, f, ensure_ascii=False)
    return found


class _StripInfoJsonCookiesPP(PostProcessor):
    """Keep browser cookies out of the ``.info.json`` next to the download.

    yt-dlp stores the cookies sent for each format URL in a ``cookies``
    field and writes it into the info JSON. With browser cookies on, that
    could put a signed-in session into a file the user may share. Registered
    at yt-dlp's ``before_dl`` stage, which runs after the JSON is written and
    before FFmpegMetadata can attach it to an MKV file.
    """

    def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        path = info.get("infojson_filename")
        if path and os.path.exists(path):
            try:
                if strip_cookies_from_info_json(path):
                    logger.info("✓ Removed browser cookies from the info JSON")
            except Exception:
                logger.exception("Could not remove cookies from the info JSON")
        return [], info


# ---------- download flow helpers ----------


def _audio_quality_label(audio_quality: str) -> str:
    return "Best (VBR)" if audio_quality == "0" else f"{audio_quality}kbps"


def _log_download_start(options: DownloadOptions) -> None:
    """Log the banner with the main settings of a download."""
    logger.info("=" * 80)
    logger.info("STARTING DOWNLOAD")
    logger.info("=" * 80)
    logger.info(f"URL: {options.url}")
    logger.info(f"Output Directory: {options.output_dir}")
    logger.info(f"Automatic Folders: {options.auto_folder}")
    logger.info(f"Format String: {options.format_string}")
    logger.info(f"Audio Only: {options.audio_only}")
    logger.info(f"Audio Quality: {_audio_quality_label(options.audio_quality)}")
    logger.info(f"Audio Format: {options.audio_format}")
    logger.info(f"Video Container: {options.video_container}")
    logger.info(f"Download Thumbnail: {options.download_thumbnail}")
    logger.info(f"Embed Thumbnail: {options.embed_thumbnail}")
    logger.info(f"Download Subtitles: {options.download_subtitles} (mode: {options.subtitle_mode})")
    logger.info(f"Subtitle Languages: {options.subtitle_languages}")
    logger.info(f"Speed Limit: {options.speed_limit}KB/s")
    # Browser name only; yt-dlp reads the cookies itself and they are never logged.
    logger.info(f"Cookies From Browser: {options.cookies_browser or 'none'}")
    logger.info(f"Proxy: {mask_proxy_url(options.proxy) or 'none'}")
    logger.info(f"Video Codec: {options.video_codec}, Audio Codec: {options.audio_codec}")
    if options.max_fps:
        logger.info(f"Max Frame Rate: {options.max_fps} fps")
    if options.custom_format:
        logger.info(f"Custom Format: {options.custom_format}")
    logger.info("=" * 80)


def _log_enabled_options(options: DownloadOptions, ydl_opts: dict[str, Any]) -> None:
    """Log one line for each option that is switched on."""
    o = options
    if o.auto_number_duplicates:
        logger.info("✓ Auto-numbering duplicates enabled")
    else:
        logger.info("✓ Skip duplicates enabled (won't overwrite)")
    lines = [
        ("merge_output_format" in ydl_opts, f"Video container format set: {o.video_container}"),
        ("ratelimit" in ydl_opts, f"Speed limit applied: {o.speed_limit}KB/s"),
        (o.download_thumbnail, "Thumbnail download enabled (converted to JPG)"),
        (
            o.embed_thumbnail and o.can_embed_thumbnail,
            "Cover art will be embedded (the JPG is kept only if the thumbnail download is also on)",
        ),
        (
            o.embed_thumbnail and not o.can_embed_thumbnail,
            "Cover art skipped: this file type cannot hold it (use MP3 or M4A audio, or MP4 or MKV video)",
        ),
        (o.download_subtitles, f"Subtitle download enabled: {ydl_opts.get('subtitleslangs')} (2s spacing)"),
        (o.download_metadata, "Metadata download enabled (JSON, description, comments)"),
        (o.download_comments, "Comments download enabled (will be saved as .txt file)"),
        ("sleep_interval_requests" in ydl_opts, "Inter-request spacing: 1s (subtitles + comments/metadata combo)"),
        (o.audio_only, f"Audio extraction enabled ({o.audio_format.upper()}, {_audio_quality_label(o.audio_quality)})"),
        ("format_sort" in ydl_opts, f"Codec preference: {ydl_opts.get('format_sort')}"),
        (bool(o.custom_format), "Custom format string replaces the quality and codec presets"),
        ("proxy" in ydl_opts, "Proxy enabled (also for info look-ups)"),
        ("cookiesfrombrowser" in ydl_opts, f"Cookies read from browser: {o.cookies_browser}"),
    ]
    for enabled, text in lines:
        if enabled:
            logger.info(f"✓ {text}")
    logger.info(f"✓ Total postprocessors: {len(ydl_opts.get('postprocessors', []))}")


def _register_photo_extractor(ydl: Any, url: str) -> None:
    """Make yt-dlp read the photos of an X post (see ``twitter_photos.py``).

    The subclass has the key of the engine's X extractor, so it takes its
    place in the extractor list. Instagram needs nothing: its extractor
    already lists the photo of each item as thumbnails.
    """
    if not needs_twitter_photos(url):
        return
    try:
        ydl.add_info_extractor(make_twitter_photo_ie()())
    except Exception:
        # Without it, an X post with a video still downloads.
        logger.exception("Could not enable photo posts for X")


# Post-processors that make no sense for a photo: they work on audio, video
# and subtitles.
_VIDEO_ONLY_PPS = (FFmpegMetadataPP, FFmpegEmbedSubtitlePP, FFmpegExtractAudioPP, EmbedThumbnailPP)


def _skip_video_pps_for_images(ydl: Any) -> None:
    """Make the video-only post-processors pass a photo item unchanged.

    The post-processors are one set for the whole download, and a post can
    mix videos and photos, so each one checks the item it gets. Uses yt-dlp's
    list of post-processors (``_pps``); if the engine changes it, the photo
    items just go through them (ffmpeg then reports a warning, no failure).
    """
    groups = getattr(ydl, "_pps", None)
    if not isinstance(groups, dict):
        logger.warning("Could not find the yt-dlp post-processor list; photos keep video-only steps")
        return
    for pp in groups.get("post_process") or []:
        if not isinstance(pp, _VIDEO_ONLY_PPS):
            continue

        def run(info: dict[str, Any], _run: Any = pp.run) -> tuple[list[str], dict[str, Any]]:
            if is_image_item(info):
                return [], info
            return _run(info)

        pp.run = run


# ---------- automatic folders ----------
#
# The output template holds the field ``AUTO_FOLDER_INFO_KEY`` (see
# download_options.py). This hook fills it in each result dict before yt-dlp
# processes it, so every file name yt-dlp computes (the video, its side
# files, the numbering check and the JSON of a whole post) has the folder.

# Result types that yt-dlp names files for. A "url" or "url_transparent"
# result is only a link: yt-dlp extracts it and passes the real result here
# again. A field set on the link would replace the one of the real result.
_FOLDER_RESULT_TYPES = ("video", "playlist", "multi_video")
_PLAYLIST_RESULT_TYPES = ("playlist", "multi_video")


def auto_folder_name(ydl: Any, info: dict[str, Any], mode: str, *, download_date: bool = True) -> str | None:
    """The folder name for ``info``, or None if the info has no value for ``mode``.

    yt-dlp evaluates the template of the mode (with its sanitizing), then
    ``safe_folder_name`` checks the result. The site mode turns the
    extractor key into a readable site name (``site_folder_name``). In the
    date mode, a video without a date gets the download month if
    ``download_date`` is True.
    """
    templates = [AUTO_FOLDER_TEMPLATES[mode]]
    if mode == AUTO_FOLDER_DATE and download_date:
        templates.append(AUTO_FOLDER_DOWNLOAD_DATE_TEMPLATE)
    for template in templates:
        try:
            value = ydl.evaluate_outtmpl(template, info, True)
        except Exception:
            logger.debug("Could not evaluate the automatic folder template", exc_info=True)
            continue
        if mode == AUTO_FOLDER_SITE:
            value = site_folder_name(value, info.get("webpage_url"))
        name = safe_folder_name(value)
        if name != AUTO_FOLDER_FALLBACK:
            return name
    return None


def _add_auto_folder_hook(ydl: Any, mode: str) -> None:
    """Fill the automatic folder field in each result before yt-dlp processes it.

    Wraps ``process_ie_result`` on this instance (yt-dlp calls it for the
    top result and for each entry of a playlist). Each item uses its own
    value, for example its own channel. The value of the playlist (or post)
    is only the fallback for an item without one. The download month comes
    last in the date mode.
    """
    original = ydl.process_ie_result
    playlist_values: list[str | None] = []

    def process_ie_result(ie_result: Any, *args: Any, **kwargs: Any) -> Any:
        result_type = ie_result.get("_type", "video") if isinstance(ie_result, dict) else None
        if result_type not in _FOLDER_RESULT_TYPES:
            return original(ie_result, *args, **kwargs)
        outer = next((value for value in reversed(playlist_values) if value), None)
        own = auto_folder_name(ydl, ie_result, mode, download_date=False)
        name = own or outer or auto_folder_name(ydl, ie_result, mode) or AUTO_FOLDER_FALLBACK
        ie_result[AUTO_FOLDER_INFO_KEY] = name
        if result_type not in _PLAYLIST_RESULT_TYPES:
            return original(ie_result, *args, **kwargs)
        playlist_values.append(own)
        try:
            return original(ie_result, *args, **kwargs)
        finally:
            playlist_values.pop()

    ydl.process_ie_result = process_ie_result


def _configure_ydl(ydl: Any, options: DownloadOptions, reserved_outputs: list[str]) -> None:
    """Add the photo, duplicate-numbering and cookie hooks; make subtitle failures non-fatal."""
    if options.uses_auto_folder:
        _add_auto_folder_hook(ydl, options.auto_folder)

    if options.cookies_browser and options.writes_info_json:
        ydl.add_post_processor(_StripInfoJsonCookiesPP(ydl), when="before_dl")

    photos = supports_photo_posts(options.url)
    if photos:
        _register_photo_extractor(ydl, options.url)
        ydl.add_post_processor(_ImageItemPP(ydl, options.image_output_template), when="video")
        _skip_video_pps_for_images(ydl)

    if options.auto_number_duplicates:
        numbering_pp = _DuplicateNumberingPP(
            ydl,
            options.output_template,
            options.extract_audio_format,
            reserved_outputs,
            image_template=options.image_output_template if photos else None,
        )
        ydl.add_post_processor(numbering_pp, when="video")
    if options.auto_number_duplicates or photos:
        # Put the plain template back after each item: a photo item sets its
        # own, and the next item may be a video.
        restore_pp = _RestoreTemplatePP(
            ydl,
            options.output_template,
            options.extract_audio_format,
            reserved_outputs,
        )
        ydl.add_post_processor(restore_pp, when="after_video")

    # A YouTube 429 on subtitles must not abort the video download.
    if options.download_subtitles:
        _make_subtitles_non_fatal(ydl)


def _make_wait_cancellable(ydl: Any, session: LiveSession) -> None:
    """Replace yt-dlp's wait for a stream that has not started with one that Cancel can end.

    yt-dlp's own loop sleeps and cannot be woken. This one has the same rule
    for the length of the wait (``wait_plan``), reports the planned start and
    the time left to the UI, and ends at once when ``session`` is stopped.
    After the wait it raises ``ReExtractInfo``, as yt-dlp does, so the page
    is read again.
    """
    wait_range = tuple(getattr(ydl, "params", {}).get("wait_for_video") or LIVE_WAIT_RETRY_SECONDS)

    def wait_for_video(ie_result: Any = None) -> None:
        ie_result = ie_result if isinstance(ie_result, dict) else {}
        # The same cases in which yt-dlp does not wait: not a video, or it has formats.
        if ie_result.get("_type", "video") != "video" or ie_result.get("formats") or ie_result.get("url"):
            return
        seconds, scheduled = wait_plan(ie_result, wait_range, time.time())
        end = time.monotonic() + seconds
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise ReExtractInfo("[wait] Wait period ended", expected=True)
            session.report_waiting(scheduled, remaining)
            if session.stop_event.wait(min(1.0, remaining)):
                raise DownloadCancelled("Download cancelled by user")

    ydl._wait_for_video = wait_for_video


def _post_json_path(ydl: Any, info_dict: dict[str, Any] | None) -> str | None:
    """Path of the JSON yt-dlp wrote for a whole post (a playlist result), or None."""
    if not info_dict or not info_dict.get("entries"):
        return None
    try:
        return ydl.prepare_filename(info_dict, "pl_infojson") or None
    except Exception:
        logger.debug("Could not work out the post JSON file name", exc_info=True)
        return None


def _require_output_files(
    info_dict: dict | None, log_bridge: _YtDlpLogBridge, *, use_warning: bool = False
) -> list[str]:
    """Return the written files, or raise if there are none.

    Success is never reported without a file on disk (see
    ``_existing_output_files``). Raising routes this through the normal
    failure path, so the UI shows the error.

    ``use_warning`` is for sites that download photos: there yt-dlp reports a
    post without video as a warning (not an error), and that text is the
    reason when nothing was downloaded.
    """
    output_files = _existing_output_files(info_dict)
    if not output_files:
        reason = log_bridge.last_error or (use_warning and log_bridge.last_warning) or "no error was reported"
        raise RuntimeError(f"yt-dlp finished without writing a file: {reason}")
    return output_files


class YtDlpWrapper:
    """
    Wrapper for yt-dlp functionality.

    Provides a simplified interface for extracting video information
    and downloading videos using yt-dlp.

    Attributes:
        progress_callback: Optional callback function for progress updates
    """

    # Class-level caches for FFmpeg and Deno paths (avoid repeated filesystem scans)
    _ffmpeg_cache = None
    _ffmpeg_cache_checked = False
    _deno_cache = None
    _deno_cache_checked = False

    def __init__(
        self,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
        preferences: DownloadPreferences | None = None,
        log_callback: Callable[[str], None] | None = None,
    ):
        """
        Initialize YtDlpWrapper.

        Args:
            progress_callback: Function to call with progress updates
                              Receives dict with progress data from yt-dlp
            preferences: Proxy and cookie settings for the info and subtitle
                look-ups. None reads the current ones at each call.
            log_callback: Function that gets a short message for the user's
                Activity log (for example, a subtitle language that the
                video does not have).
        """
        self.progress_callback = progress_callback
        self._log_callback = log_callback
        self._preferences = preferences
        self._download_cancelled = False
        self._transfer_started = False
        self._last_error = None
        self._last_error_type = None
        self._user_error: str | None = None
        # Result of the last successful download() (reset on every call)
        self._last_output_files: list[str] = []
        self._last_title: str | None = None
        # Live stream recording (see live_recording.py)
        self._live: LiveSession | None = None
        self._recording_kept = False
        logger.debug("YtDlpWrapper initialized")

    @property
    def last_error(self) -> str | None:
        """Error message of the last failed download, or None."""
        return self._last_error

    @property
    def user_error(self) -> str | None:
        """A clear, translated reason for the last failure, or None.

        Set for cookie, sign-in and proxy failures (see
        ``download_preferences.explain_download_error``). It is then also
        the ``last_error``.
        """
        return self._user_error

    def _network_opts(self) -> dict[str, Any]:
        """Proxy and cookie options for an info or subtitle look-up."""
        preferences = self._preferences or get_download_preferences()
        return preferences.network_opts()

    @property
    def last_output_files(self) -> list[str]:
        """Final file paths of the last successful download.

        These are the post-processed paths yt-dlp reports (merged .mp4,
        converted .mp3), and each one existed when the download finished.
        The list is empty before a download and after a failed one.
        """
        return list(self._last_output_files)

    @property
    def last_title(self) -> str | None:
        """Video title of the last successful download, or None."""
        return self._last_title

    @property
    def recording_kept(self) -> bool:
        """True if the last download was a live recording that Stop (or the
        maximum length) ended and that left a file. It then counts as done."""
        return self._recording_kept

    def _get_ffmpeg_location(self) -> str | None:
        """
        Find FFmpeg executable location (cached after first lookup).

        Checks multiple locations:
        1. PyInstaller bundled location (when running from a frozen build)
        2. System PATH (the primary source on Linux/macOS)
        3. Current directory

        The executable name is platform-aware: ``ffmpeg.exe`` on Windows,
        ``ffmpeg`` elsewhere. On Linux the app relies on a system FFmpeg
        installed via the package manager (``apt install ffmpeg``); the
        binary is not bundled.

        Returns:
            Path to directory containing ffmpeg, or None if not found
        """
        # Return cached result if already checked
        if YtDlpWrapper._ffmpeg_cache_checked:
            return YtDlpWrapper._ffmpeg_cache

        import shutil

        result = None
        ffmpeg_binary = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"

        # Method 1: Check if running from PyInstaller bundle
        if getattr(sys, "frozen", False):
            bundle_dir = getattr(sys, "_MEIPASS", None)
            if bundle_dir:
                ffmpeg_path = os.path.join(bundle_dir, ffmpeg_binary)
                if os.path.exists(ffmpeg_path):
                    logger.debug(f"Found FFmpeg in bundle: {bundle_dir}")
                    result = bundle_dir

        # Method 2: Check system PATH
        if result is None:
            ffmpeg_exe = shutil.which("ffmpeg")
            if ffmpeg_exe:
                ffmpeg_dir = os.path.dirname(ffmpeg_exe)
                logger.debug(f"Found FFmpeg in PATH: {ffmpeg_dir}")
                result = ffmpeg_dir

        # Method 3: Check current directory
        if result is None:
            current_dir = os.path.dirname(os.path.abspath(__file__))
            ffmpeg_path = os.path.join(current_dir, ffmpeg_binary)
            if os.path.exists(ffmpeg_path):
                logger.debug(f"Found FFmpeg in current dir: {current_dir}")
                result = current_dir

        if result is None:
            logger.warning("FFmpeg not found in any location")

        # Cache the result
        YtDlpWrapper._ffmpeg_cache = result
        YtDlpWrapper._ffmpeg_cache_checked = True
        return result

    @classmethod
    def reset_deno_cache(cls) -> None:
        """Forget the cached Deno lookup, so the next call searches again.

        Called after the startup thread has downloaded Deno, because a lookup
        that ran before the download finished has cached "not found".
        """
        cls._deno_cache = None
        cls._deno_cache_checked = False

    @staticmethod
    def _bundled_deno(deno_binary: str) -> str | None:
        """Return the Deno copy in the PyInstaller folder (``sys._MEIPASS``), or None."""
        bundle_dir = getattr(sys, "_MEIPASS", None)
        if not bundle_dir:
            return None
        deno_path = os.path.join(bundle_dir, deno_binary)
        if not os.path.exists(deno_path):
            return None
        logger.debug(f"Found Deno in bundle: {deno_path}")
        return deno_path

    def _get_deno_location(self) -> str | None:
        """
        Find Deno executable location (cached after first lookup).

        Precedence (the first match wins):
        1. Bundled copy in the PyInstaller folder (``sys._MEIPASS``). Only
           the frozen Windows build bundles Deno.
        2. Project-local ``deno/`` folder. Source runs only, where the
           auto-installer puts its download.
        3. System PATH (``shutil.which("deno")``).
        4. The copy downloaded to the app data folder,
           ``<APP_DATA_DIR>/deno/<DENO_VERSION>/``. This is where a frozen
           build without a bundled Deno (Linux) puts its download.

        A system deno wins over the app data copy, the same order the
        installer uses (utils/deno_installer.py). The executable name is
        platform-aware: ``deno.exe`` on Windows, ``deno`` elsewhere.

        Returns:
            Path to deno executable, or None if not found
        """
        # Return cached result if already checked
        if YtDlpWrapper._deno_cache_checked:
            return YtDlpWrapper._deno_cache

        import shutil

        from ..utils.deno_installer import get_app_data_deno_dir

        result = None
        frozen = getattr(sys, "frozen", False)
        deno_binary = "deno.exe" if os.name == "nt" else "deno"

        # Method 1: Check if running from PyInstaller bundle
        if frozen:
            result = YtDlpWrapper._bundled_deno(deno_binary)

        # Method 2: Check project-local deno/ folder (source runs)
        if result is None and not frozen:
            deno_local = _project_root / "deno" / deno_binary
            if deno_local.exists():
                logger.debug(f"Found Deno locally: {deno_local}")
                result = str(deno_local)

        # Method 3: Check system PATH
        if result is None:
            deno_exe = shutil.which("deno")
            if deno_exe:
                logger.debug(f"Found Deno in PATH: {deno_exe}")
                result = deno_exe

        # Method 4: Check the copy downloaded to the app data folder
        if result is None:
            deno_downloaded = get_app_data_deno_dir() / deno_binary
            if deno_downloaded.is_file():
                logger.debug(f"Found downloaded Deno: {deno_downloaded}")
                result = str(deno_downloaded)

        if result is None:
            logger.warning("Deno not found - YouTube JS challenges may be limited")

        # Cache the result
        YtDlpWrapper._deno_cache = result
        YtDlpWrapper._deno_cache_checked = True
        return result

    def get_video_info(self, url: str) -> VideoInfo | None:
        """
        Extract video information without downloading.

        Args:
            url: Video URL

        Returns:
            VideoInfo object with metadata, or None on error

        Example:
            >>> wrapper = YtDlpWrapper()
            >>> info = wrapper.get_video_info("https://youtube.com/watch?v=...")
            >>> print(info.title)
        """
        logger.info(f"Extracting video info: {url}")

        # Detect FFmpeg location (may be needed for some extractors)
        ffmpeg_location = self._get_ffmpeg_location()

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": False,
            "skip_download": True,
            "noplaylist": True,  # Never process the full playlist - only the single video
        }

        # Set FFmpeg location if found
        if ffmpeg_location:
            ydl_opts["ffmpeg_location"] = ffmpeg_location

        # Set Deno JS runtime path if found (for YouTube JS challenge solving)
        deno_path = self._get_deno_location()
        if deno_path:
            ydl_opts["js_runtimes"] = {"deno": {"path": deno_path}}

        # Same proxy and browser cookies as the download itself.
        ydl_opts.update(self._network_opts())
        # A photo post has no formats; look it up instead of failing.
        if supports_photo_posts(url):
            ydl_opts["ignore_no_formats_error"] = True

        try:
            with YoutubeDL(ydl_opts) as ydl:
                _register_photo_extractor(ydl, url)
                info_dict = ydl.extract_info(url, download=False)

                if info_dict is None:
                    logger.error("No information extracted from URL")
                    return None

                video_info = VideoInfo.from_yt_dlp_dict(info_dict)
                logger.info(f"Video info extracted: {video_info.title}")
                return video_info

        except Exception:
            logger.exception("Error extracting video info")
            return None

    def get_available_subtitles(self, url: str) -> dict:
        """
        Get available subtitle languages for a video.

        Args:
            url: Video URL

        Returns:
            Dictionary of {lang_code: {'name': lang_name, 'auto': is_auto_generated}}

        Example:
            >>> wrapper = YtDlpWrapper()
            >>> subs = wrapper.get_available_subtitles("https://youtube.com/watch?v=...")
            >>> print(subs)
            {'en': {'name': 'English', 'auto': False}, 'es': {'name': 'Spanish', 'auto': True}}
        """
        logger.info(f"Fetching available subtitles: {url}")

        # Detect FFmpeg location
        ffmpeg_location = self._get_ffmpeg_location()

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "listsubtitles": False,  # Don't print to console
            "noplaylist": True,  # Never process the full playlist, only the single video
        }

        if ffmpeg_location:
            ydl_opts["ffmpeg_location"] = ffmpeg_location

        # Set Deno JS runtime path if found
        deno_path = self._get_deno_location()
        if deno_path:
            ydl_opts["js_runtimes"] = {"deno": {"path": deno_path}}

        # Same proxy and browser cookies as the download itself.
        ydl_opts.update(self._network_opts())

        try:
            with YoutubeDL(ydl_opts) as ydl:
                info_dict = ydl.extract_info(url, download=False)

                if info_dict is None:
                    logger.warning("No information extracted from URL")
                    return {}

                result = {}

                # Get manual subtitles
                manual_subs = info_dict.get("subtitles", {})
                for lang_code, _sub_list in manual_subs.items():
                    result[lang_code] = {"name": self._get_language_name(lang_code), "auto": False}

                # Get automatic subtitles
                auto_subs = info_dict.get("automatic_captions", {})
                for lang_code, _sub_list in auto_subs.items():
                    if lang_code not in result:  # Prefer manual over auto
                        result[lang_code] = {"name": self._get_language_name(lang_code), "auto": True}

                logger.info(
                    f"Found {len(result)} subtitle languages ({len(manual_subs)} manual, {len(auto_subs)} auto)"
                )

                # Debug: Log first 20 language codes to help troubleshoot
                if result:
                    sample_langs = list(result.keys())[:20]
                    logger.debug(f"Sample of available languages: {', '.join(sample_langs)}")

                    # Check if Hebrew is available (YouTube uses both 'he' and 'iw' for Hebrew)
                    if "he" in result or "iw" in result:
                        logger.info("✓ Hebrew subtitles are available!")
                    else:
                        logger.warning("⚠ Hebrew subtitles NOT found in available languages")

                return result

        except Exception:
            logger.exception("Error fetching subtitles")
            return {}

    def _get_language_name(self, lang_code: str) -> str:
        """
        Convert language code to display name.

        Args:
            lang_code: ISO language code (e.g., 'en', 'es', 'fr')

        Returns:
            Human-readable language name
        """
        # Common language codes mapping to translation keys (language_name_<code>)
        language_keys = {
            "en": "language_name_en",
            "es": "language_name_es",
            "fr": "language_name_fr",
            "de": "language_name_de",
            "it": "language_name_it",
            "pt": "language_name_pt",
            "ru": "language_name_ru",
            "ja": "language_name_ja",
            "ko": "language_name_ko",
            "zh": "language_name_zh",
            "zh-Hans": "language_name_zh_hans",
            "zh-Hant": "language_name_zh_hant",
            "ar": "language_name_ar",
            "hi": "language_name_hi",
            "he": "language_name_he",
            "iw": "language_name_he",  # Old ISO 639 code for Hebrew (still used by YouTube)
            "nl": "language_name_nl",
            "pl": "language_name_pl",
            "tr": "language_name_tr",
            "sv": "language_name_sv",
            "da": "language_name_da",
            "no": "language_name_no",
            "fi": "language_name_fi",
            "cs": "language_name_cs",
            "el": "language_name_el",
            "hu": "language_name_hu",
            "ro": "language_name_ro",
            "th": "language_name_th",
            "vi": "language_name_vi",
            "id": "language_name_id",
            "uk": "language_name_uk",
        }

        key = language_keys.get(lang_code)
        return tr(key) if key else lang_code.upper()

    def download(self, options: DownloadOptions) -> bool:
        """
        Download one video with the given options.

        Args:
            options: The user's choices for this download.

        Returns:
            True if the download wrote at least one file, False otherwise.
            On success, ``last_output_files`` and ``last_title`` hold the
            result. On failure, ``last_error`` holds the reason (it stays
            None after a cancel).

        Example:
            >>> wrapper = YtDlpWrapper(progress_callback=my_callback)
            >>> success = wrapper.download(
            ...     DownloadOptions(
            ...         "https://youtube.com/watch?v=...",
            ...         "/downloads",
            ...         "bestvideo+bestaudio/best",
            ...         download_subtitles=True,
            ...         selected_subtitles=["en", "es"],
            ...         video_container="mp4",
            ...     )
            ... )
        """
        _log_download_start(options)
        self._reset_result()
        ydl_opts = self._prepare_ydl_opts(options)

        # Added after the options were logged: the bridge is an object, not config.
        log_bridge = _YtDlpLogBridge(
            photo_site=supports_photo_posts(options.url),
            cancel_check=self._stop_if_cancelled_while_reading,
        )
        ydl_opts["logger"] = log_bridge

        # Output paths this download reserved for auto-numbering; released
        # in the finally block below.
        reserved_outputs: list[str] = []
        self._begin_live(options)
        try:
            return self._run_download(options, ydl_opts, log_bridge, reserved_outputs)
        except Exception as e:
            if self._download_cancelled:
                # The progress hook stopped the download for a user cancel:
                # not a failure, and no error text is kept.
                logger.info("Download stopped by cancel request")
                return False
            self._record_failure(e, log_bridge, options)
            return False
        finally:
            self._end_live()
            # The file exists now (or the download failed), so the
            # reservation is no longer needed.
            _release_outputs(reserved_outputs)

    def _reset_result(self) -> None:
        """Clear the cancel flag and the result of the previous download."""
        self._download_cancelled = False
        self._transfer_started = False
        self._last_error = None
        self._last_error_type = None
        self._user_error = None
        self._last_output_files = []
        self._last_title = None
        self._recording_kept = False
        self._live = None

    def _prepare_ydl_opts(self, options: DownloadOptions) -> dict[str, Any]:
        """Find FFmpeg and Deno, build the yt-dlp options and log them."""
        logger.info("\n[STEP 1/5] Detecting FFmpeg location...")
        ffmpeg_location = self._get_ffmpeg_location()
        if ffmpeg_location:
            logger.info(f"✓ FFmpeg found at: {ffmpeg_location}")
        else:
            logger.warning("⚠ FFmpeg not found - some downloads may fail")

        logger.info("\n[STEP 2/5] Building yt-dlp options...")
        logger.info(f"✓ Filename template: {options.filename_template}")
        ydl_opts = build_ydl_opts(
            options,
            progress_hooks=[self._progress_hook],
            ffmpeg_location=ffmpeg_location,
            deno_path=self._get_deno_location(),
        )
        logger.info("\n[STEP 3/5] Enabled options and postprocessors:")
        _log_enabled_options(options, ydl_opts)

        logger.info("\n[STEP 4/5] Final yt-dlp configuration:")
        logger.info(json.dumps(redact_ydl_opts(ydl_opts), indent=2, default=str))
        return ydl_opts

    def _run_download(
        self,
        options: DownloadOptions,
        ydl_opts: dict[str, Any],
        log_bridge: _YtDlpLogBridge,
        reserved_outputs: list[str],
    ) -> bool:
        """Run yt-dlp and record the result. Raises on a failed download."""
        logger.info("\n[STEP 5/5] Initializing yt-dlp and starting download...")
        with YoutubeDL(ydl_opts) as ydl:
            if self._download_cancelled:
                logger.info("Download cancelled before starting")
                return False

            _configure_ydl(ydl, options, reserved_outputs)
            if self._live is not None:
                _make_wait_cancellable(ydl, self._live)
            logger.info("✓ yt-dlp initialized successfully")
            logger.info(f"✓ Starting download from: {options.url}")

            info_dict = self._extract_info(ydl, options.url)
            kept_files = self._kept_recording_files(info_dict)

            if self._download_cancelled:
                logger.info("Download was cancelled")
                return False

            output_files = kept_files or _require_output_files(
                info_dict, log_bridge, use_warning=supports_photo_posts(options.url)
            )
            if info_dict:
                self._report_missing_subtitles(options, info_dict)
                write_side_files(
                    info_dict,
                    metadata=options.download_metadata,
                    comments=options.download_comments,
                    post_json=_post_json_path(ydl, info_dict),
                )
            self._record_success(output_files, info_dict or {})
            return True

    # -- live stream recording ---------------------------------------------

    def _begin_live(self, options: DownloadOptions) -> None:
        """Start the live session of a live recording (none for a normal download)."""
        self._live = None
        if not options.live_stream:
            return
        if options.live_from_start and not supports_live_from_start(options.url):
            self._tell_user(tr("live_log_from_start_youtube_only"))
        self._live = LiveSession(
            max_seconds=options.live_max_seconds,
            emit=self._emit_progress,
            log=self._tell_user,
        )
        install_process_tracker(_external_downloader)
        bind_session(self._live)

    def _end_live(self) -> None:
        """Stop the helper thread of the live session. The session stays for the result."""
        if self._live is not None:
            bind_session(None)
            self._live.close()

    def _emit_progress(self, data: dict[str, Any]) -> None:
        """Send a progress report that does not come from yt-dlp (waiting, FFmpeg recording)."""
        if self.progress_callback and not self._download_cancelled:
            self.progress_callback(data)

    def _extract_info(self, ydl: Any, url: str) -> dict[str, Any] | None:
        """Run yt-dlp. A live recording that was stopped may end with an error; that is not a failure."""
        try:
            return ydl.extract_info(url, download=True)
        except (KeyboardInterrupt, Exception):
            if not self._can_keep_recording():
                raise
            logger.info("The stopped live recording ended with an error; keeping the file", exc_info=True)
            return None

    def _can_keep_recording(self) -> bool:
        """True if a recording was running and Stop (or the maximum length) ended it."""
        live = self._live
        return live is not None and live.recording and live.stop_requested and not self._download_cancelled

    def _kept_recording_files(self, info_dict: dict[str, Any] | None) -> list[str]:
        """The files of a recording that was stopped, or [] if this was not one.

        Normally yt-dlp has finished the file. If it ended with an error, the
        ``.part`` file is renamed. If nothing was recorded, the download
        counts as cancelled.
        """
        if not self._can_keep_recording():
            return []
        files = _existing_output_files(info_dict)
        if not files and self._live is not None:
            kept = finalize_part_file(self._live.part_path, ".ts" if self._live.mpegts else "")
            files = [kept] if kept else []
        if files:
            self._recording_kept = True
            self._tell_user(tr("live_log_recording_kept"))
        else:
            self._download_cancelled = True
        return files

    def _tell_user(self, message: str) -> None:
        """Send a message to the Activity log, if the caller gave a callback."""
        logger.info(message)
        if self._log_callback:
            try:
                self._log_callback(message)
            except Exception:
                logger.exception("Error in log callback")

    def _report_missing_subtitles(self, options: DownloadOptions, info_dict: dict[str, Any] | None) -> None:
        """Tell the user when a requested subtitle language is not available.

        yt-dlp skips such a language and logs it at DEBUG only.
        """
        if not options.download_subtitles:
            return
        try:
            notices = subtitle_notices(info_dict, options.subtitle_language_list)
        except Exception:
            logger.debug("Could not check the subtitle languages", exc_info=True)
            return
        for kind, languages in notices:
            if kind == "none":
                self._tell_user(tr("log_subs_none_available"))
            else:
                self._tell_user(tr("log_subs_languages_missing", langs=", ".join(languages)))

    def _record_success(self, output_files: list[str], info_dict: dict[str, Any]) -> None:
        """Store the result of a finished download."""
        logger.info("\n" + "=" * 80)
        logger.info("✓✓✓ DOWNLOAD COMPLETED SUCCESSFULLY ✓✓✓")
        logger.info("=" * 80)
        # Set only on success, so a failure never leaves stale paths.
        self._last_output_files = output_files
        title = info_dict.get("title")
        self._last_title = title if isinstance(title, str) and title else None

    def _record_failure(self, error: Exception, log_bridge: _YtDlpLogBridge, options: DownloadOptions) -> None:
        """Store the error for the UI and log it with its traceback.

        A cookie, sign-in or proxy failure gets a clear, translated reason
        (``user_error``) instead of yt-dlp's text, which names command-line
        options the app does not have. The yt-dlp text stays in the log.
        """
        self._user_error = explain_download_error(
            [str(error), log_bridge.last_error],
            cookies_browser=options.cookies_browser,
            proxy=options.proxy,
            url=options.url,
        )
        self._last_error = self._user_error or str(error)
        self._last_error_type = type(error).__name__

        # logger.exception() records the error type, message, and full
        # traceback in one entry; the banner lines keep it easy to spot.
        logger.error("\n" + "=" * 80)
        logger.error("✗✗✗ DOWNLOAD FAILED ✗✗✗")
        logger.error("=" * 80)
        logger.exception("Download failed")
        logger.error("=" * 80)

    def _stop_if_cancelled_while_reading(self) -> None:
        """Stop at the next yt-dlp message while it reads page data.

        yt-dlp sends a message for nearly every page request, so a cancel acts
        within a moment. Once the transfer started, the progress hook takes
        over, and this check does nothing, so a merge or conversion is never
        cut off halfway. A single request that never answers still waits for
        the network timeout.
        """
        if self._download_cancelled and not self._transfer_started:
            logger.debug("Log bridge detected cancellation while reading the page")
            raise DownloadCancelled("Download cancelled by user")

    def cancel_download(self) -> None:
        """
        Cancel the current download.

        This sets a flag. The progress hook raises DownloadCancelled at the
        next progress report. While yt-dlp reads page data (no progress
        reports yet) the log bridge raises it at the next yt-dlp message.
        """
        logger.info("Download cancellation requested")
        live = self._live
        if live is not None:
            # A recording that runs is ended cleanly and kept. Before it runs
            # (waiting for the stream), this is a normal cancel.
            if not live.recording:
                self._download_cancelled = True
            live.request_stop()
            return
        self._download_cancelled = True

    def _progress_hook(self, d: dict[str, Any]) -> None:
        """
        Internal progress hook called by yt-dlp.

        Args:
            d: Progress dictionary from yt-dlp
        """
        # A cancel stops the download at the next progress report (each chunk
        # or fragment) instead of after the whole file. yt-dlp lets
        # DownloadCancelled from a hook pass up to extract_info.
        live = self._live
        if live is not None and d.get("status") == "downloading":
            d["live"] = True
            live.note_hook(d)
            if live.stop_requested and not self._download_cancelled:
                # yt-dlp ends a live download cleanly on KeyboardInterrupt and
                # still merges and finishes the file.
                raise KeyboardInterrupt
        if self._download_cancelled:
            logger.debug("Progress hook detected cancellation")
            raise DownloadCancelled("Download cancelled by user")
        self._transfer_started = True

        # Call user's progress callback if provided
        if self.progress_callback:
            try:
                self.progress_callback(d)
            except Exception:
                logger.exception("Error in progress callback")

    @staticmethod
    def format_selector_error(format_spec: str) -> str | None:
        """Parse a format string with yt-dlp, without any network access.

        Returns:
            yt-dlp's error message, or None if the string parses. Some bad
            strings raise other errors than SyntaxError (``"b[asr<1.5.5]"``
            raises ValueError), so every error counts as a bad string.
        """
        try:
            with YoutubeDL({"quiet": True, "logger": _YtDlpLogBridge()}) as ydl:
                ydl.build_format_selector(format_spec)
        except Exception as e:
            return str(e) or type(e).__name__
        return None

    @staticmethod
    def get_ytdlp_version() -> str:
        """
        Get yt-dlp version string.

        Returns:
            Version string
        """
        try:
            return ytdlp_version.__version__
        except Exception:
            return "Unknown"
