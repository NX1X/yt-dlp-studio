"""
Download statistics computed from the history.

Pure functions over ``HistoryEntry`` objects. Nothing is stored or sent: the
numbers come from the history file the app already keeps.

Sizes: only a completed download has a file, so only completed entries add
to a size. A completed entry with no saved size (an old entry) is counted in
``unknown_size`` and adds nothing, so a size is never shown as 0 by mistake.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .download_options import site_folder_name

STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"


@dataclass
class StatGroup:
    """Counts for one site or one month."""

    name: str
    downloads: int = 0
    completed: int = 0
    size_bytes: int = 0
    unknown_size: int = 0  # completed entries without a saved size

    def add(self, status: str, size: object) -> None:
        self.downloads += 1
        if status != STATUS_COMPLETED:
            return
        self.completed += 1
        if isinstance(size, (int, float)) and size > 0:
            self.size_bytes += int(size)
        else:
            self.unknown_size += 1


@dataclass
class HistoryStats:
    """The result of ``compute_history_stats``."""

    total: StatGroup = field(default_factory=lambda: StatGroup(""))
    failed: int = 0
    cancelled: int = 0
    sites: list[StatGroup] = field(default_factory=list)  # most downloads first
    months: list[StatGroup] = field(default_factory=list)  # newest first


def site_name_of(entry) -> str:
    """Readable site name of an entry ("YouTube"), or "" if it has no host.

    Uses the same names as the automatic folders (``site_folder_name``), so
    ``youtube.com`` and ``music.youtube.com`` do not split. Old entries
    without a ``platform`` use the host of the link.
    """
    url = getattr(entry, "url", "") or ""
    host = (getattr(entry, "platform", "") or "").strip().lower()
    if not host:
        try:
            host = (urlparse(url).hostname or "").lower()
        except ValueError:
            host = ""
        for prefix in ("www.", "m."):
            if host.startswith(prefix):
                host = host[len(prefix) :]
    if not host:
        return ""
    return site_folder_name(host, url) or host


def month_of(entry) -> str:
    """Month of an entry as YYYY-MM."""
    return f"{entry.timestamp.year:04d}-{entry.timestamp.month:02d}"


def compute_history_stats(entries: Iterable) -> HistoryStats:
    """Count the entries in one pass.

    An entry with no site goes into a group with the name "" (the caller
    shows it as unknown).
    """
    stats = HistoryStats()
    sites: dict[str, StatGroup] = {}
    months: dict[str, StatGroup] = {}
    for entry in entries:
        status = entry.status
        stats.total.add(status, entry.file_size)
        if status == STATUS_FAILED:
            stats.failed += 1
        elif status == STATUS_CANCELLED:
            stats.cancelled += 1
        site = site_name_of(entry)
        sites.setdefault(site, StatGroup(site)).add(status, entry.file_size)
        month = month_of(entry)
        months.setdefault(month, StatGroup(month)).add(status, entry.file_size)
    stats.sites = sorted(sites.values(), key=lambda group: (-group.downloads, group.name.lower()))
    stats.months = sorted(months.values(), key=lambda group: group.name, reverse=True)
    return stats
