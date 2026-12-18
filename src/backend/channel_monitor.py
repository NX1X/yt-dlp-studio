"""
Monitored channels and playlists: data, file and check rules.

A monitor is a channel or playlist URL that the app checks from time to time.
Videos that are new since the last check go to the download queue as normal
tasks. This module holds the parts that need no Qt and no network:

- ``Monitor``: one monitored URL, with the ids of the videos already seen.
- ``MonitorStore``: reads and writes ``monitors.json`` (versioned, atomic).
- ``is_due``: is a monitor due for a check (robust to a changed clock).
- ``apply_entries``: what a list of fetched entries means for one monitor.
- ``task_for_entry``: the queue task for one new video.

Rules:

- The first successful check of a new monitor only takes note of the videos
  that exist now ("seen"). Nothing is downloaded, except the newest N if the
  user asked for it when adding the monitor.
- At most ``MAX_NEW_PER_CHECK`` videos are queued per check. The others stay
  unseen, so the next check takes them. Nothing is skipped.
- The ids of seen videos are capped (``MAX_SEEN``). Ids that are still in the
  fetched list are never dropped, or a long playlist would look new again.
- A bad or damaged file never stops the app: see ``utils/file_formats.py``.
  A single bad entry is skipped.

The check itself (network) is in ``channel_monitor_fetcher.py``. The timer
and the thread are in ``channel_monitor_manager.py``.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ..models.download_task import DownloadTask
from ..utils.constants import APP_DATA_DIR, AUDIO_FORMATS, VIDEO_CONTAINER_FORMATS
from ..utils.file_formats import MONITORS_FORMAT, FileState, load_json_file, save_json_file
from ..utils.logger import get_logger
from .download_options import AUTO_FOLDER_CHANNEL, valid_max_fps
from .download_presets import DownloadPreset

logger = get_logger()

MONITORS_FILE = "monitors.json"

MAX_NEW_PER_CHECK = 20
MAX_SEEN = 2000
# The newest videos that "Also download the last 5" takes.
LAST_N_CHOICES = (0, 5)
MAX_MONITORS = 200
MAX_URL_LENGTH = 2048
MAX_NAME_LENGTH = 120
MAX_ERROR_LENGTH = 300


@dataclass
class FeedEntry:
    """One video from a flat listing of a channel or playlist."""

    id: str
    url: str
    title: str = ""
    # Seconds since 1970 if the site gave one, else 0. Used only to order the
    # videos when every new one has it.
    timestamp: float = 0.0


@dataclass
class Monitor:
    """One monitored channel or playlist."""

    url: str
    name: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    # Name of a download preset, "" for the Download tab defaults.
    preset: str = ""
    enabled: bool = True
    # ISO time (UTC) of the last check, successful or not. "" = never.
    last_check: str = ""
    # ISO time (UTC) of the last check that worked. "" = never.
    last_success: str = ""
    # Short text of the last failure, "" if the last check worked.
    last_error: str = ""
    # False until the first check worked (it only notes the existing videos).
    seeded: bool = False
    # How many of the newest videos the first check queues (0 or 5).
    first_last_n: int = 0
    seen: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "url": self.url,
            "name": self.name,
            "preset": self.preset,
            "enabled": self.enabled,
            "last_check": self.last_check,
            "last_success": self.last_success,
            "last_error": self.last_error,
            "seeded": self.seeded,
            "first_last_n": self.first_last_n,
            "seen": list(self.seen),
        }

    @classmethod
    def from_dict(cls, data: Any) -> Monitor | None:
        """A monitor from a file entry, or None if the entry is not usable."""
        if not isinstance(data, dict):
            return None
        url = data.get("url")
        if not isinstance(url, str) or not valid_monitor_url(url.strip()):
            return None
        seen_raw = data.get("seen")
        seen = [item for item in seen_raw if isinstance(item, str) and item] if isinstance(seen_raw, list) else []
        monitor_id = data.get("id")
        first_last_n = data.get("first_last_n")
        return cls(
            url=url.strip(),
            name=_text(data.get("name"), MAX_NAME_LENGTH),
            id=monitor_id if isinstance(monitor_id, str) and monitor_id else uuid.uuid4().hex,
            preset=_text(data.get("preset"), MAX_NAME_LENGTH),
            enabled=data.get("enabled") is not False,
            last_check=_text(data.get("last_check"), 40),
            last_success=_text(data.get("last_success"), 40),
            last_error=_text(data.get("last_error"), MAX_ERROR_LENGTH),
            seeded=data.get("seeded") is True,
            first_last_n=first_last_n if first_last_n in LAST_N_CHOICES and type(first_last_n) is int else 0,
            seen=seen[-(MAX_SEEN * 2) :],
        )


@dataclass
class CheckResult:
    """What ``apply_entries`` decided."""

    new_entries: list[FeedEntry] = field(default_factory=list)
    # True if this was the first check (existing videos were only noted).
    seeded_now: bool = False
    # How many new videos wait for the next check because of the cap.
    deferred: int = 0


def _text(value: Any, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def valid_monitor_url(url: str) -> bool:
    """True for a plain http or https URL of a sensible length."""
    if not url or len(url) > MAX_URL_LENGTH or any(ord(ch) < 32 for ch in url):
        return False
    lowered = url.lower()
    return (lowered.startswith("https://") or lowered.startswith("http://")) and len(url.split("://", 1)[1]) > 0


# ---------- time ----------


def utc_now() -> datetime:
    return datetime.now(UTC)


def parse_time(value: str) -> datetime | None:
    """An ISO time from the file as an aware UTC time, or None."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def format_time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds")


# A last check this far ahead of the clock means the clock went back.
_CLOCK_SKEW = timedelta(minutes=2)


def next_check_time(monitor: Monitor, interval_minutes: int, now: datetime) -> datetime:
    """When the monitor is due next. ``now`` if it never ran or the clock went back."""
    last = parse_time(monitor.last_check)
    if last is None or last > now + _CLOCK_SKEW:
        return now
    return last + timedelta(minutes=interval_minutes)


def is_due(monitor: Monitor, interval_minutes: int, now: datetime) -> bool:
    """True if an enabled monitor must be checked now.

    A check is due when the interval passed since the last one. A missing or
    unreadable time, or a last check in the future (the clock was set back),
    also counts as due. After a sleep the first tick therefore checks at once.
    """
    if not monitor.enabled:
        return False
    return now >= next_check_time(monitor, interval_minutes, now)


# ---------- the check rules ----------


def trim_seen(seen: Sequence[str], current: Sequence[str], cap: int = MAX_SEEN) -> list[str]:
    """Keep at most ``cap`` ids, but never drop an id that is in ``current``.

    ``seen`` is in the order the ids were added. Older ids go first.
    """
    current_set = set(current)
    ordered: list[str] = []
    marker: set[str] = set()
    for item in seen:
        if item not in marker:
            marker.add(item)
            ordered.append(item)
    if len(ordered) <= cap:
        return ordered
    must_keep = sum(1 for item in ordered if item in current_set)
    droppable = len(ordered) - must_keep
    drop = min(droppable, len(ordered) - cap)
    result = []
    for item in ordered:
        if drop > 0 and item not in current_set:
            drop -= 1
            continue
        result.append(item)
    return result


def _oldest_first(entries: list[FeedEntry]) -> list[FeedEntry]:
    """Sites list the newest video first. Use dates if every entry has one."""
    if entries and all(entry.timestamp > 0 for entry in entries):
        return sorted(entries, key=lambda entry: entry.timestamp)
    return list(reversed(entries))


def apply_entries(
    monitor: Monitor,
    entries: Iterable[FeedEntry],
    now: datetime,
    max_new: int = MAX_NEW_PER_CHECK,
) -> CheckResult:
    """
    Update ``monitor`` after a successful fetch and say which videos to queue.

    The monitor gets the new "seen" ids, the check times and no error. The
    caller saves the store, then queues ``new_entries``.

    Args:
        monitor: The monitor that was checked
        entries: The fetched videos, in the order of the site (newest first)
        now: Time of the check
        max_new: Most videos to queue in this check
    """
    listed: list[FeedEntry] = []
    ids: set[str] = set()
    for entry in entries:
        if entry.id and entry.id not in ids:
            ids.add(entry.id)
            listed.append(entry)

    stamp = format_time(now)
    monitor.last_check = stamp
    monitor.last_success = stamp
    monitor.last_error = ""
    result = CheckResult()

    if not monitor.seeded:
        # First check: note every video that exists now. Only the newest N
        # are queued, if the user asked for them.
        taken = _oldest_first(listed[: monitor.first_last_n]) if monitor.first_last_n else []
        result.new_entries = taken
        result.seeded_now = True
        monitor.seeded = True
        monitor.first_last_n = 0
        monitor.seen = trim_seen([*monitor.seen, *(entry.id for entry in reversed(listed))], [e.id for e in listed])
        return result

    seen = set(monitor.seen)
    fresh = [entry for entry in listed if entry.id not in seen]
    ordered = _oldest_first(fresh)
    result.new_entries = ordered[:max_new]
    result.deferred = max(0, len(ordered) - max_new)
    # Only the videos that are taken are marked as seen. The others come next time.
    monitor.seen = trim_seen([*monitor.seen, *(entry.id for entry in result.new_entries)], [e.id for e in listed])
    return result


def record_failure(monitor: Monitor, message: str, now: datetime) -> None:
    """Note a failed check. The next try is one interval later (or by Check now)."""
    monitor.last_check = format_time(now)
    monitor.last_error = _text(message, MAX_ERROR_LENGTH) or "error"


# ---------- tasks ----------


def task_for_entry(
    entry: FeedEntry,
    preset: DownloadPreset | None,
    default_quality: str,
    default_folder: str,
) -> DownloadTask:
    """
    The queue task for one new video.

    Without a preset the task uses the plain Download tab defaults (a preset
    with no changes). Files go to the preset folder if it exists, else to the
    normal download folder. The task puts the file in a folder named after
    the channel, whatever the global setting for automatic folders is.

    The file name and format options of a preset (name template, codecs,
    custom format) are global settings of the app and do not apply here.
    """
    chosen = preset or DownloadPreset(name="", quality=default_quality)
    folder = chosen.output_directory if chosen.output_directory and os.path.isdir(chosen.output_directory) else ""
    return DownloadTask(
        url=entry.url,
        output_directory=folder or default_folder,
        quality=chosen.quality,
        audio_only=chosen.audio_only,
        download_thumbnail=chosen.download_thumbnail,
        download_subtitles=chosen.download_subtitles,
        subtitle_languages=chosen.subtitle_languages or "en",
        speed_limit=chosen.speed_limit,
        max_fps=0 if chosen.audio_only else valid_max_fps(chosen.max_fps),
        video_container=VIDEO_CONTAINER_FORMATS.get(chosen.video_container),
        audio_format=AUDIO_FORMATS.get(chosen.audio_format, "mp3"),
        download_metadata=chosen.download_metadata,
        download_comments=chosen.download_comments,
        auto_number_duplicates=True,
        auto_folder=AUTO_FOLDER_CHANNEL,
        title=entry.title,
    )


# ---------- the file ----------


class MonitorStore:
    """The list of monitors and its JSON file."""

    def __init__(self, path: Path | None = None):
        self.path = path or APP_DATA_DIR / MONITORS_FILE
        self.monitors: list[Monitor] = []

    def load(self) -> list[Monitor]:
        """Read the file. A missing or damaged file gives an empty list."""
        self.monitors = []
        result = load_json_file(self.path, MONITORS_FORMAT)
        if result.state in (FileState.MISSING, FileState.DAMAGED) or result.data is None:
            return self.monitors
        items = result.data.get("monitors")
        if not isinstance(items, list):
            logger.warning("The monitors file has no list of monitors")
            return self.monitors
        used: set[str] = set()
        for item in items[:MAX_MONITORS]:
            monitor = Monitor.from_dict(item)
            if monitor is None:
                logger.warning("Skipped an unusable entry in the monitors file")
                continue
            if monitor.id in used:
                monitor.id = uuid.uuid4().hex
            used.add(monitor.id)
            self.monitors.append(monitor)
        return self.monitors

    def save(self) -> bool:
        """Write the file atomically. Returns False (and logs) if that fails."""
        try:
            save_json_file(self.path, MONITORS_FORMAT, {"monitors": [m.to_dict() for m in self.monitors]})
            return True
        except Exception:
            logger.exception("Could not save the monitors file")
            return False

    def find(self, monitor_id: str) -> Monitor | None:
        return next((m for m in self.monitors if m.id == monitor_id), None)

    def add(self, url: str, name: str = "", preset: str = "", first_last_n: int = 0) -> Monitor | None:
        """Add a monitor. Returns None if the URL is bad, is monitored already or the list is full."""
        url = url.strip()
        if not valid_monitor_url(url) or len(self.monitors) >= MAX_MONITORS:
            return None
        if any(m.url == url for m in self.monitors):
            return None
        monitor = Monitor(
            url=url,
            name=_text(name, MAX_NAME_LENGTH),
            preset=_text(preset, MAX_NAME_LENGTH),
            first_last_n=first_last_n if first_last_n in LAST_N_CHOICES else 0,
        )
        self.monitors.append(monitor)
        self.save()
        return monitor

    def remove(self, monitor_id: str) -> bool:
        monitor = self.find(monitor_id)
        if monitor is None:
            return False
        self.monitors.remove(monitor)
        self.save()
        return True
