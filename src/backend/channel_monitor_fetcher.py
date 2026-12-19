"""
Cheap listing of a channel or playlist for the monitors.

One flat yt-dlp call (``extract_flat``) lists the videos with their ids and
URLs. It does not fetch the full info of each video, so a check is a few
requests. This runs in a worker thread (see ``channel_monitor_manager.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..utils.logger import get_logger
from .channel_monitor import FeedEntry, valid_monitor_url
from .download_preferences import get_download_preferences

logger = get_logger()

# Most entries one check reads. A longer list is cut here.
MAX_FETCH_ENTRIES = 3000
# Seconds a single network request may take.
SOCKET_TIMEOUT = 20
_MAX_NESTING = 3

# Takes a URL, returns the flat info dict of yt-dlp (tests inject a fake).
Extractor = Callable[[str], dict[str, Any] | None]


class FetchError(Exception):
    """The listing failed. The message is short and safe to show."""


def default_extractor(url: str) -> dict[str, Any] | None:
    """Run yt-dlp with flat extraction. Imported late, so tests need no yt-dlp."""
    from .playlist_fetcher import YoutubeDL

    options = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
        "playlistend": MAX_FETCH_ENTRIES,
        "socket_timeout": SOCKET_TIMEOUT,
        "retries": 2,
        "extractor_retries": 1,
        **get_download_preferences().network_opts(),
    }
    with YoutubeDL(options) as ydl:
        return ydl.extract_info(url, download=False)


def fetch_entries(url: str, extractor: Extractor | None = None) -> tuple[str, list[FeedEntry]]:
    """
    List the videos of a channel or playlist.

    Returns:
        The title of the channel or playlist ("" if unknown) and the videos in
        the order of the site (newest first for a channel)

    Raises:
        FetchError: If the site gives no list, or the call fails
    """
    try:
        info = (extractor or default_extractor)(url)
    except FetchError:
        raise
    except Exception as error:
        # Only the first line: yt-dlp errors can be long.
        message = str(error).strip()
        text = message.splitlines()[0] if message else type(error).__name__
        logger.warning(f"Monitor check failed: {text}")
        raise FetchError(text) from error
    if not isinstance(info, dict):
        raise FetchError("no information")
    entries = _flatten(info, 0)
    if not entries and "entries" not in info:
        # A single video link has no list. A monitor needs a channel or playlist.
        raise FetchError("not a channel or playlist")
    title = info.get("title") if isinstance(info.get("title"), str) else ""
    return title or "", entries[:MAX_FETCH_ENTRIES]


def _flatten(info: dict[str, Any], depth: int) -> list[FeedEntry]:
    result: list[FeedEntry] = []
    items = info.get("entries")
    if items is None or depth > _MAX_NESTING:
        return result
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("entries") is not None:
            result.extend(_flatten(item, depth + 1))
            continue
        entry = _entry_from(item)
        if entry is not None:
            result.append(entry)
    return result


def _entry_from(item: dict[str, Any]) -> FeedEntry | None:
    url = item.get("webpage_url") or item.get("url")
    if not isinstance(url, str) or not valid_monitor_url(url):
        return None
    raw_id = item.get("id")
    video_id = raw_id if isinstance(raw_id, str) and raw_id else url
    timestamp = item.get("timestamp")
    title = item.get("title")
    return FeedEntry(
        id=video_id,
        url=url,
        title=title if isinstance(title, str) else "",
        timestamp=float(timestamp) if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool) else 0.0,
    )
