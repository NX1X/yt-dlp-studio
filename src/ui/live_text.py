"""Texts for live stream recording in the Queue tab and the "Now downloading" panel."""

from datetime import datetime

from ..models.download_task import DownloadTask
from ..utils.translations import tr
from .display_format import ltr


def live_waiting_text(task: DownloadTask) -> str:
    """ "Waiting for the stream to start", with the planned start when yt-dlp gave one.

    Args:
        task: A task with ``live_waiting`` set.
    """
    start = task.live_scheduled_start
    if not start:
        return tr("live_waiting_status")
    try:
        when = datetime.fromtimestamp(start).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return tr("live_waiting_status")
    return tr("live_waiting_status_at", time=ltr(when))
