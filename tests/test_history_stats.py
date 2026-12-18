"""Tests for the download statistics: the counting and the dialog."""

import time
from datetime import datetime

import pytest

import src.backend.history_manager as hm_module
import src.ui.history_tab as ht_module
from src.backend.history_manager import HistoryManager
from src.backend.history_stats import compute_history_stats, site_name_of
from src.models.download_history import HistoryEntry
from src.ui.display_format import strip_isolates
from src.ui.history_stats_dialog import HistoryStatsDialog
from src.ui.history_tab import HistoryTab
from src.utils.translations import get_translation_manager, tr


@pytest.fixture(autouse=True)
def english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


def make(url="https://youtube.com.example.net/v1", status="completed", size=1000, month=(2026, 11), platform=""):
    return HistoryEntry(
        url=url,
        title="Sample title",
        quality="Best Quality",
        output_directory="/tmp/none",
        filename="a.mp4",
        status=status,
        timestamp=datetime(month[0], month[1], 5, 12, 0),
        file_size=size,
        platform=platform,
    )


def test_empty_history():
    stats = compute_history_stats([])
    assert stats.total.downloads == 0
    assert stats.sites == []
    assert stats.months == []


def test_counts_and_sizes():
    entries = [
        make(size=1000),
        make(size=2000),
        make(status="failed", size=500),
        make(status="cancelled", size=0),
    ]
    stats = compute_history_stats(entries)
    assert stats.total.downloads == 4
    assert stats.total.completed == 2
    assert stats.failed == 1
    assert stats.cancelled == 1
    # A failed download adds no size.
    assert stats.total.size_bytes == 3000
    assert stats.total.unknown_size == 0


def test_missing_size_is_counted_and_unknown():
    stats = compute_history_stats([make(size=0), make(size=4000)])
    assert stats.total.downloads == 2
    assert stats.total.size_bytes == 4000
    assert stats.total.unknown_size == 1


def test_site_names_merge_extractor_variants():
    entries = [
        make(platform="youtube.com", url="https://www.youtube.com/watch?v=a"),
        make(platform="music.youtube.com", url="https://music.youtube.com/watch?v=x"),
        make(platform="", url="https://www.other.example/clip"),
        make(platform="other.example", url="https://other.example/a"),
    ]
    stats = compute_history_stats(entries)
    names = {group.name: group.downloads for group in stats.sites}
    assert names == {"YouTube": 2, "other.example": 2}


def test_site_from_url_when_platform_is_missing():
    assert site_name_of(make(platform="", url="https://www.youtube.com/watch?v=q")) == "YouTube"
    assert site_name_of(make(platform="", url="")) == ""


def test_months_sorted_newest_first():
    entries = [make(month=(2026, 3)), make(month=(2025, 12)), make(month=(2026, 3)), make(month=(2026, 11))]
    stats = compute_history_stats(entries)
    assert [(g.name, g.downloads) for g in stats.months] == [("2026-11", 1), ("2026-03", 2), ("2025-12", 1)]


def test_large_history_is_fast():
    entries = [
        make(url=f"https://host{i % 50}.example.net/{i}", month=(2020 + i % 6, 1 + i % 12)) for i in range(20000)
    ]
    start = time.perf_counter()
    stats = compute_history_stats(entries)
    assert time.perf_counter() - start < 2.0
    assert stats.total.downloads == 20000


def test_dialog_shows_totals_and_tables(qtbot):
    dialog = HistoryStatsDialog(
        [
            make(size=2_000_000, url="https://www.youtube.com/watch?v=a", platform="youtube.com"),
            make(size=0, url="https://www.youtube.com/watch?v=b", platform="youtube.com"),
            make(status="failed", url="https://www.youtube.com/watch?v=c", platform="youtube.com"),
        ]
    )
    qtbot.addWidget(dialog)
    assert dialog.total_value.text() == "3"
    assert dialog.failed_value.text() == "1"
    assert "unknown" in strip_isolates(dialog.size_value.text())
    assert "1 of them has" in dialog.note_label.text()
    assert dialog.sites_table.rowCount() == 1
    assert strip_isolates(dialog.sites_table.item(0, 0).text()) == "YouTube"
    assert dialog.sites_table.item(0, 1).text() == "3"
    assert dialog.months_table.rowCount() == 1
    assert strip_isolates(dialog.months_table.item(0, 0).text()) == "2026-11"


def test_dialog_unknown_size_only(qtbot):
    dialog = HistoryStatsDialog([make(size=0)])
    qtbot.addWidget(dialog)
    assert dialog.sites_table.item(0, 2).text() == tr("text_unknown_label")


def test_dialog_empty(qtbot):
    dialog = HistoryStatsDialog([])
    qtbot.addWidget(dialog)
    assert dialog.empty_label.text() == tr("stats_empty")
    assert not hasattr(dialog, "sites_table")


def test_dialog_hebrew(qtbot):
    get_translation_manager().set_language("he")
    dialog = HistoryStatsDialog([make(size=0), make(size=0)])
    qtbot.addWidget(dialog)
    assert dialog.windowTitle() == tr("history_statistics")
    assert "2" in dialog.note_label.text()
    assert dialog.sites_table.item(0, 2).text() == tr("text_unknown_label")


def test_history_tab_button_opens_dialog(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(hm_module, "APP_DATA_DIR", tmp_path)
    manager = HistoryManager()
    manager.history.entries.append(make())
    opened = []
    monkeypatch.setattr(ht_module.HistoryStatsDialog, "exec", lambda self: opened.append(self.stats.total.downloads))
    tab = HistoryTab(manager)
    qtbot.addWidget(tab)
    tab.stats_button.click()
    assert opened == [1]
