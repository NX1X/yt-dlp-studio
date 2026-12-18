"""
Tests for monitored channels and playlists.

Offline only: a fake extractor returns flat yt-dlp style dicts, the clock is
a fake, and the queue is paused with no real worker. Covers the first check
(seeding, "last 5"), new videos, the cap of 20 per check, the due rule,
a deleted preset, a damaged or old monitors.json, error state, the timeout
and the dialog in English and Hebrew. Hosts and ids are made up.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest

from src.backend.channel_monitor import (
    MAX_NEW_PER_CHECK,
    MAX_SEEN,
    FeedEntry,
    Monitor,
    MonitorStore,
    apply_entries,
    format_time,
    is_due,
    next_check_time,
    task_for_entry,
    trim_seen,
)
from src.backend.channel_monitor_fetcher import FetchError, fetch_entries
from src.backend.channel_monitor_manager import ChannelMonitorManager
from src.backend.config_manager import ConfigManager
from src.backend.download_presets import DownloadPreset
from src.backend.queue_manager import QueueManager
from src.models.app_config import AppConfig
from src.ui.monitor_dialog import MonitorDialog
from src.utils.translations import get_translation_manager, tr

URL = "https://youtube.com.example.net/@madeup"
T0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


class FakeClock:
    def __init__(self, now: datetime = T0):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


def entries(*numbers: int) -> list[FeedEntry]:
    """Videos in site order. Give the newest number first."""
    return [FeedEntry(id=f"vid{n:04d}", url=f"https://youtube.com.example.net/watch?v=vid{n:04d}") for n in numbers]


def flat_info(*numbers: int) -> dict:
    return {
        "title": "Made Up Channel",
        "entries": [
            {"id": f"vid{n:04d}", "url": f"https://youtube.com.example.net/watch?v=vid{n:04d}", "title": f"T{n}"}
            for n in numbers
        ],
    }


class FakeFeed:
    """A fake extractor. ``numbers`` is the current list, newest first."""

    def __init__(self, *numbers: int):
        self.numbers = list(numbers)
        self.calls = 0
        self.error: Exception | None = None

    def __call__(self, url: str):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return flat_info(*self.numbers)


def run_now(function, done):
    """A runner that works at once, like the thread would."""
    try:
        done(function(), None)
    except FetchError as error:
        done(None, str(error))
    except Exception as error:  # noqa: BLE001 - same as the thread
        done(None, str(error))


# ---------- pure rules ----------


class TestApplyEntries:
    def test_first_check_seeds_and_queues_nothing(self):
        monitor = Monitor(url=URL)
        result = apply_entries(monitor, entries(3, 2, 1), T0)
        assert result.new_entries == []
        assert result.seeded_now
        assert monitor.seeded
        assert set(monitor.seen) == {"vid0001", "vid0002", "vid0003"}
        assert monitor.last_check == format_time(T0)
        assert monitor.last_error == ""

    def test_last_five_option_takes_the_newest_five_oldest_first(self):
        monitor = Monitor(url=URL, first_last_n=5)
        result = apply_entries(monitor, entries(*range(10, 0, -1)), T0)
        assert [e.id for e in result.new_entries] == [f"vid{n:04d}" for n in (6, 7, 8, 9, 10)]
        assert len(monitor.seen) == 10
        assert monitor.first_last_n == 0  # used once

    def test_last_five_with_fewer_videos(self):
        monitor = Monitor(url=URL, first_last_n=5)
        assert len(apply_entries(monitor, entries(2, 1), T0).new_entries) == 2

    def test_new_ids_are_queued_once(self):
        monitor = Monitor(url=URL)
        apply_entries(monitor, entries(2, 1), T0)
        second = apply_entries(monitor, entries(4, 3, 2, 1), T0 + timedelta(hours=1))
        assert [e.id for e in second.new_entries] == ["vid0003", "vid0004"]
        third = apply_entries(monitor, entries(4, 3, 2, 1), T0 + timedelta(hours=2))
        assert third.new_entries == []

    def test_cap_of_20_carries_over_oldest_first(self):
        monitor = Monitor(url=URL)
        apply_entries(monitor, entries(1), T0)
        newest_first = entries(*range(46, 0, -1))
        first = apply_entries(monitor, newest_first, T0 + timedelta(hours=1))
        assert len(first.new_entries) == MAX_NEW_PER_CHECK
        assert first.deferred == 25
        assert first.new_entries[0].id == "vid0002"
        second = apply_entries(monitor, newest_first, T0 + timedelta(hours=2))
        assert len(second.new_entries) == MAX_NEW_PER_CHECK
        assert second.new_entries[0].id == "vid0022"
        third = apply_entries(monitor, newest_first, T0 + timedelta(hours=3))
        assert [e.id for e in third.new_entries] == [f"vid{n:04d}" for n in range(42, 47)]
        assert third.deferred == 0
        everything = {e.id for r in (first, second, third) for e in r.new_entries}
        assert len(everything) == 45  # nothing skipped, nothing twice

    def test_dates_order_the_videos_when_all_have_one(self):
        monitor = Monitor(url=URL, seeded=True)
        listed = [
            FeedEntry(id="b", url="https://youtube.com.example.net/b", timestamp=200.0),
            FeedEntry(id="a", url="https://youtube.com.example.net/a", timestamp=100.0),
        ]
        assert [e.id for e in apply_entries(monitor, listed, T0).new_entries] == ["a", "b"]

    def test_duplicates_in_the_list_count_once(self):
        monitor = Monitor(url=URL, seeded=True)
        listed = entries(1, 1, 2)
        assert len(apply_entries(monitor, listed, T0).new_entries) == 2

    def test_seen_ids_are_capped_but_current_ids_stay(self):
        old = [f"old{i}" for i in range(MAX_SEEN + 50)]
        current = ["c1", "c2"]
        kept = trim_seen([*old, *current], current)
        assert len(kept) == MAX_SEEN
        assert "c1" in kept and "c2" in kept
        assert "old0" not in kept and f"old{MAX_SEEN + 49}" in kept

    def test_long_list_is_not_cut_below_what_is_listed(self):
        current = [f"v{i}" for i in range(MAX_SEEN + 100)]
        assert set(trim_seen(current, current)) == set(current)


class TestDue:
    def test_never_checked_is_due(self):
        assert is_due(Monitor(url=URL), 60, T0)

    def test_interval_not_passed(self):
        monitor = Monitor(url=URL, last_check=format_time(T0))
        assert not is_due(monitor, 60, T0 + timedelta(minutes=59))
        assert is_due(monitor, 60, T0 + timedelta(minutes=60))

    def test_disabled_is_never_due(self):
        assert not is_due(Monitor(url=URL, enabled=False), 60, T0)

    def test_clock_set_back_is_due(self):
        monitor = Monitor(url=URL, last_check=format_time(T0 + timedelta(days=3)))
        assert is_due(monitor, 1440, T0)

    def test_bad_time_is_due(self):
        assert is_due(Monitor(url=URL, last_check="not a time"), 60, T0)

    def test_long_sleep_is_due_at_once(self):
        monitor = Monitor(url=URL, last_check=format_time(T0))
        assert is_due(monitor, 60, T0 + timedelta(hours=9))

    def test_next_check_time(self):
        monitor = Monitor(url=URL, last_check=format_time(T0))
        assert next_check_time(monitor, 30, T0) == T0 + timedelta(minutes=30)


class TestTask:
    def test_defaults_use_channel_folder_and_the_download_folder(self, tmp_path):
        task = task_for_entry(entries(1)[0], None, "720p", str(tmp_path))
        assert task.auto_folder == "channel"
        assert task.output_directory == str(tmp_path)
        assert task.quality == "720p"
        assert not task.audio_only

    def test_preset_options(self, tmp_path):
        preset = DownloadPreset(name="Audio", audio_only=True, quality="Best Quality", download_subtitles=True)
        task = task_for_entry(entries(1)[0], preset, "720p", str(tmp_path))
        assert task.audio_only
        assert task.download_subtitles
        assert task.max_fps == 0

    def test_missing_preset_folder_falls_back(self, tmp_path):
        preset = DownloadPreset(name="P", output_directory=str(tmp_path / "gone"))
        assert task_for_entry(entries(1)[0], preset, "720p", str(tmp_path)).output_directory == str(tmp_path)


# ---------- the file ----------


class TestStore:
    def test_round_trip(self, tmp_path):
        store = MonitorStore(tmp_path / "monitors.json")
        monitor = store.add(URL, preset="P", first_last_n=5)
        monitor.seen = ["a", "b"]
        store.save()
        again = MonitorStore(tmp_path / "monitors.json")
        loaded = again.load()
        assert [m.url for m in loaded] == [URL]
        assert loaded[0].preset == "P" and loaded[0].first_last_n == 5 and loaded[0].seen == ["a", "b"]
        assert json.loads((tmp_path / "monitors.json").read_text())["version"] == 1

    def test_no_duplicate_url_and_bad_urls(self, tmp_path):
        store = MonitorStore(tmp_path / "monitors.json")
        assert store.add(URL) is not None
        assert store.add(URL) is None
        assert store.add("not a url") is None
        assert store.add("file:///etc/passwd") is None
        assert store.add("javascript:alert(1)") is None

    def test_damaged_file_is_kept_and_ignored(self, tmp_path):
        path = tmp_path / "monitors.json"
        path.write_text("{ not json", encoding="utf-8")
        assert MonitorStore(path).load() == []
        assert (tmp_path / "monitors.json.bad").exists()

    def test_old_file_without_version_loads(self, tmp_path):
        path = tmp_path / "monitors.json"
        path.write_text(json.dumps({"monitors": [{"url": URL}]}), encoding="utf-8")
        loaded = MonitorStore(path).load()
        assert len(loaded) == 1 and loaded[0].enabled and loaded[0].seen == []

    def test_bad_entries_are_skipped(self, tmp_path):
        path = tmp_path / "monitors.json"
        data = {
            "version": 1,
            "monitors": [
                "text",
                {"url": 5},
                {"url": "ftp://x.example.net/a"},
                {"url": URL, "seen": ["a", 3, None, ""], "enabled": "yes", "first_last_n": 99, "id": ""},
            ],
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        loaded = MonitorStore(path).load()
        assert len(loaded) == 1
        assert loaded[0].seen == ["a"] and loaded[0].first_last_n == 0 and loaded[0].id

    def test_wrong_layout_gives_empty_list(self, tmp_path):
        path = tmp_path / "monitors.json"
        path.write_text(json.dumps({"version": 1, "monitors": "x"}), encoding="utf-8")
        assert MonitorStore(path).load() == []

    def test_newer_file_loads_and_is_backed_up(self, tmp_path):
        path = tmp_path / "monitors.json"
        path.write_text(json.dumps({"version": 9, "monitors": [{"url": URL}]}), encoding="utf-8")
        store = MonitorStore(path)
        assert len(store.load()) == 1
        store.save()
        assert (tmp_path / "monitors.json.v9.bak").exists()


# ---------- the fetcher ----------


class TestFetcher:
    def test_flat_entries(self):
        title, found = fetch_entries(URL, lambda url: flat_info(2, 1))
        assert title == "Made Up Channel"
        assert [e.id for e in found] == ["vid0002", "vid0001"]

    def test_nested_tabs_are_flattened(self):
        info = {"entries": [flat_info(1), flat_info(2)]}
        assert [e.id for e in fetch_entries(URL, lambda url: info)[1]] == ["vid0001", "vid0002"]

    def test_entries_without_url_are_skipped(self):
        info = {"entries": [{"id": "x"}, {"id": "y", "url": "https://youtube.com.example.net/y"}, "junk", None]}
        assert [e.id for e in fetch_entries(URL, lambda url: info)[1]] == ["y"]

    def test_single_video_is_not_a_feed(self):
        with pytest.raises(FetchError):
            fetch_entries(URL, lambda url: {"id": "one", "title": "A video"})

    def test_exception_becomes_short_fetch_error(self):
        def boom(url):
            raise RuntimeError("HTTP Error 404\nlong trace")

        with pytest.raises(FetchError, match="HTTP Error 404") as info:
            fetch_entries(URL, boom)
        assert "\n" not in str(info.value)

    def test_none_result(self):
        with pytest.raises(FetchError):
            fetch_entries(URL, lambda url: None)


# ---------- the manager ----------


@pytest.fixture
def config_manager(tmp_path):
    manager = ConfigManager(tmp_path / "config.json")
    config = manager.load_config()
    config.output_directory = str(tmp_path / "downloads")
    manager.save_config(config)
    return manager


@pytest.fixture
def queue_manager():
    manager = QueueManager(max_concurrent=3)
    manager.pause_queue()
    return manager


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def feed():
    return FakeFeed(3, 2, 1)


@pytest.fixture
def manager(qtbot, tmp_path, config_manager, queue_manager, clock, feed):
    return ChannelMonitorManager(
        queue_manager,
        config_manager,
        store=MonitorStore(tmp_path / "monitors.json"),
        extractor=feed,
        now_fn=clock,
        runner=run_now,
    )


def queued_urls(queue_manager) -> list[str]:
    return [task.url for task in queue_manager.queue.get_all_tasks()]


class TestManager:
    def test_add_checks_at_once_and_only_seeds(self, manager, queue_manager, feed):
        monitor = manager.add_monitor(URL)
        assert feed.calls == 1
        assert monitor.seeded and monitor.name == "Made Up Channel"
        assert queued_urls(queue_manager) == []

    def test_last_five_option_queues_videos(self, manager, queue_manager, feed):
        feed.numbers = list(range(8, 0, -1))
        manager.add_monitor(URL, first_last_n=5)
        assert len(queued_urls(queue_manager)) == 5
        assert all(task.auto_folder == "channel" for task in queue_manager.queue.get_all_tasks())

    def test_new_video_after_the_interval(self, manager, queue_manager, clock, feed):
        manager.add_monitor(URL)
        feed.numbers = [4, 3, 2, 1]
        manager.check_due()
        assert feed.calls == 1  # not due yet
        clock.advance(minutes=61)
        manager.check_due()
        assert feed.calls == 2
        assert queued_urls(queue_manager) == ["https://youtube.com.example.net/watch?v=vid0004"]

    def test_global_auto_folder_is_not_changed(self, manager, config_manager, feed):
        feed.numbers = [2, 1]
        manager.add_monitor(URL, first_last_n=5)
        assert config_manager.get_config().auto_folder == "off"

    def test_interval_setting_is_used(self, manager, config_manager, clock, feed):
        manager.add_monitor(URL)
        config_manager.update_config(monitor_interval_minutes=360)
        clock.advance(minutes=61)
        manager.check_due()
        assert feed.calls == 1
        clock.advance(hours=5)
        manager.check_due()
        assert feed.calls == 2

    def test_cap_carries_over_between_checks(self, manager, queue_manager, clock, feed):
        manager.add_monitor(URL)
        feed.numbers = list(range(40, 0, -1))
        messages = []
        manager.message.connect(lambda text, warning: messages.append(text))
        clock.advance(minutes=61)
        manager.check_due()
        assert len(queued_urls(queue_manager)) == 20
        assert any("wait for the next check" in text for text in messages)
        clock.advance(minutes=61)
        manager.check_due()
        assert len(queued_urls(queue_manager)) == 37  # 40 listed, 3 were seen at the first check
        assert len(set(queued_urls(queue_manager))) == 37

    def test_error_state_and_recovery(self, manager, queue_manager, clock, feed):
        monitor = manager.add_monitor(URL)
        feed.error = RuntimeError("HTTP Error 503")
        warnings = []
        manager.message.connect(lambda text, warning: warnings.append(warning))
        clock.advance(minutes=61)
        manager.check_due()
        assert "503" in monitor.last_error
        assert warnings == [True]
        assert monitor.last_check == format_time(clock.now)
        clock.advance(minutes=30)
        manager.check_due()
        assert feed.calls == 2  # one interval back-off after a failure
        feed.error = None
        feed.numbers = [4, 3, 2, 1]
        manager.check_now(monitor.id)
        assert monitor.last_error == ""
        assert len(queued_urls(queue_manager)) == 1

    def test_failure_on_first_check_keeps_the_monitor_unseeded(self, manager, feed):
        feed.error = RuntimeError("offline")
        monitor = manager.add_monitor(URL, first_last_n=5)
        assert not monitor.seeded and monitor.first_last_n == 5 and monitor.last_error

    def test_check_now_works_for_a_disabled_monitor(self, manager, feed):
        monitor = manager.add_monitor(URL)
        manager.set_enabled(monitor.id, False)
        manager.check_now(monitor.id)
        assert feed.calls == 2

    def test_disabled_monitor_is_skipped_by_the_timer(self, manager, clock, feed):
        monitor = manager.add_monitor(URL)
        manager.set_enabled(monitor.id, False)
        clock.advance(days=3)
        manager.check_due()
        assert feed.calls == 1
        assert manager.next_check(monitor) is None

    def test_deleted_preset_falls_back_and_is_logged(self, manager, config_manager, queue_manager, clock, feed):
        preset = DownloadPreset(name="Audio only", audio_only=True)
        config_manager.update_config(download_presets=[preset.to_dict()])
        monitor = manager.add_monitor(URL, preset="Audio only")
        config_manager.update_config(download_presets=[])
        messages = []
        manager.message.connect(lambda text, warning: messages.append((text, warning)))
        feed.numbers = [4, 3, 2, 1]
        clock.advance(minutes=61)
        manager.check_due()
        assert monitor.preset == ""
        assert not queue_manager.queue.get_all_tasks()[0].audio_only
        assert any(warning and "Audio only" in text for text, warning in messages)

    def test_existing_preset_is_used(self, manager, config_manager, queue_manager, clock, feed):
        config_manager.update_config(download_presets=[DownloadPreset(name="Audio only", audio_only=True).to_dict()])
        manager.add_monitor(URL, preset="Audio only")
        feed.numbers = [4, 3, 2, 1]
        clock.advance(minutes=61)
        manager.check_due()
        assert queue_manager.queue.get_all_tasks()[0].audio_only

    def test_new_videos_wait_while_the_queue_is_paused(self, manager, queue_manager, clock, feed):
        manager.add_monitor(URL)
        feed.numbers = [4, 3, 2, 1]
        clock.advance(minutes=61)
        manager.check_due()
        assert queue_manager.is_paused
        assert queue_manager.get_worker(queue_manager.queue.get_all_tasks()[0]) is None

    def test_one_check_at_a_time(self, qtbot, tmp_path, config_manager, queue_manager, clock, feed):
        waiting = []
        manager = ChannelMonitorManager(
            queue_manager,
            config_manager,
            store=MonitorStore(tmp_path / "m.json"),
            extractor=feed,
            now_fn=clock,
            runner=lambda function, done: waiting.append((function, done)),
        )
        first = manager.add_monitor(URL)
        second = manager.add_monitor(URL + "2")
        assert len(waiting) == 1 and manager.busy_id == first.id
        manager.check_due()
        assert len(waiting) == 1
        function, done = waiting.pop()
        run_now(function, done)
        assert manager.busy_id == second.id  # the next one starts when the first ends
        assert len(waiting) == 1

    def test_timeout_sets_error_and_drops_the_late_result(self, qtbot, tmp_path, config_manager, queue_manager, clock):
        waiting = []
        manager = ChannelMonitorManager(
            queue_manager,
            config_manager,
            store=MonitorStore(tmp_path / "m.json"),
            extractor=FakeFeed(2, 1),
            now_fn=clock,
            runner=lambda function, done: waiting.append((function, done)),
        )
        monitor = manager.add_monitor(URL)
        manager._on_timeout()
        assert manager.busy_id is None
        assert monitor.last_error == tr("monitor_error_timeout")
        function, done = waiting[0]
        run_now(function, done)  # the late result
        assert not monitor.seeded and monitor.last_error == tr("monitor_error_timeout")

    def test_remove_during_a_check(self, qtbot, tmp_path, config_manager, queue_manager, clock):
        waiting = []
        manager = ChannelMonitorManager(
            queue_manager,
            config_manager,
            store=MonitorStore(tmp_path / "m.json"),
            extractor=FakeFeed(2, 1),
            now_fn=clock,
            runner=lambda function, done: waiting.append((function, done)),
        )
        monitor = manager.add_monitor(URL)
        manager.remove_monitor(monitor.id)
        run_now(*waiting[0])
        assert manager.monitors == [] and manager.busy_id is None

    def test_state_survives_a_restart(self, manager, tmp_path, config_manager, queue_manager, clock, feed):
        manager.add_monitor(URL)
        again = ChannelMonitorManager(
            queue_manager,
            config_manager,
            store=MonitorStore(tmp_path / "monitors.json"),
            extractor=feed,
            now_fn=clock,
            runner=run_now,
        )
        assert again.monitors[0].seeded
        feed.numbers = [4, 3, 2, 1]
        again.check_due()
        assert feed.calls == 1  # not due: the last check is saved

    def test_stop_ends_the_timer(self, manager):
        manager.start()
        assert manager._timer.isActive()
        manager.stop()
        assert not manager._timer.isActive()

    def test_real_thread_runner_reaches_the_gui_thread(self, qtbot, tmp_path, config_manager, queue_manager, clock):
        manager = ChannelMonitorManager(
            queue_manager,
            config_manager,
            store=MonitorStore(tmp_path / "m.json"),
            extractor=FakeFeed(2, 1),
            now_fn=clock,
        )
        monitor = manager.add_monitor(URL)
        qtbot.waitUntil(lambda: monitor.seeded, timeout=5000)
        qtbot.waitUntil(lambda: manager.busy_id is None, timeout=5000)
        qtbot.waitUntil(lambda: not manager.running_threads(), timeout=5000)


class TestConfig:
    def test_default_and_bad_values(self):
        assert AppConfig(output_directory="x").monitor_interval_minutes == 60
        assert AppConfig(output_directory="x", monitor_interval_minutes=7).monitor_interval_minutes == 60
        assert AppConfig(output_directory="x", monitor_interval_minutes=True).monitor_interval_minutes == 60
        assert AppConfig(output_directory="x", monitor_interval_minutes=360).monitor_interval_minutes == 360


# ---------- the dialog ----------


class TestDialog:
    def test_add_remove_toggle_and_check(self, qtbot, manager, config_manager, monkeypatch, feed):
        from PySide6.QtWidgets import QMessageBox

        dialog = MonitorDialog(manager, config_manager)
        qtbot.addWidget(dialog)
        dialog.url_input.setText("nonsense")
        dialog.add_button.click()
        assert not dialog.error_label.isHidden()
        dialog.url_input.setText(URL)
        dialog.add_button.click()
        assert dialog.error_label.isHidden()
        assert dialog.table.rowCount() == 1
        assert dialog.table.item(0, 4).text() == tr("monitor_status_ok")
        dialog.table.selectRow(0)
        dialog.toggle_button.click()
        assert dialog.table.item(0, 4).text() == tr("monitor_status_disabled")
        dialog.toggle_button.click()
        calls = feed.calls
        dialog.check_button.click()
        assert feed.calls == calls + 1
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
        dialog.remove_button.click()
        assert dialog.table.rowCount() == 0

    def test_error_text_is_shown(self, qtbot, manager, config_manager, feed):
        feed.error = RuntimeError("HTTP Error 404")
        manager.add_monitor(URL)
        dialog = MonitorDialog(manager, config_manager)
        qtbot.addWidget(dialog)
        assert "404" in dialog.table.item(0, 4).text()

    def test_interval_choice_is_saved(self, qtbot, manager, config_manager):
        dialog = MonitorDialog(manager, config_manager)
        qtbot.addWidget(dialog)
        dialog.interval_combo.setCurrentIndex(dialog.interval_combo.findData(1440))
        assert config_manager.get_config().monitor_interval_minutes == 1440

    def test_presets_are_listed(self, qtbot, manager, config_manager):
        config_manager.update_config(download_presets=[DownloadPreset(name="Audio only", audio_only=True).to_dict()])
        dialog = MonitorDialog(manager, config_manager)
        qtbot.addWidget(dialog)
        assert [dialog.preset_combo.itemText(i) for i in range(dialog.preset_combo.count())][1:] == ["Audio only"]

    def test_hebrew_texts(self, qtbot, manager, config_manager):
        from PySide6.QtCore import Qt

        get_translation_manager().set_language("he")
        manager.add_monitor(URL)
        dialog = MonitorDialog(manager, config_manager)
        qtbot.addWidget(dialog)
        assert dialog.windowTitle() == "ערוצים ופלייליסטים במעקב"
        assert dialog.table.horizontalHeaderItem(1).text() == "תבנית"
        assert dialog.url_input.layoutDirection() == Qt.LeftToRight


class TestTranslations:
    def test_counts_use_the_one_form(self):
        from src.utils.translations import tr_count

        assert "1 new video" in tr_count("monitor_log_queued", 1, name="X")
        assert "3 new videos" in tr_count("monitor_log_queued", 3, name="X")
        get_translation_manager().set_language("he")
        assert "סרטון חדש אחד" in tr_count("monitor_log_queued", 1, name="X")
        assert "3 סרטונים" in tr_count("monitor_log_queued", 3, name="X")


class TestTaskAutoFolder:
    def test_task_mode_beats_the_global_setting(self):
        from src.backend.download_options import AUTO_FOLDER_CHANNEL, AUTO_FOLDER_OFF
        from src.backend.download_preferences import DownloadPreferences
        from src.backend.download_worker import download_options_for

        task = task_for_entry(entries(1)[0], None, "Best Quality", "/tmp/downloads")
        off = DownloadPreferences(auto_folder=AUTO_FOLDER_OFF)
        assert download_options_for(task, off).auto_folder == AUTO_FOLDER_CHANNEL
        task.auto_folder = None
        assert download_options_for(task, off).auto_folder == AUTO_FOLDER_OFF

    def test_task_mode_is_saved_in_the_queue_file(self):
        from src.models.download_task import DownloadTask

        task = task_for_entry(entries(1)[0], None, "Best Quality", "/tmp/downloads")
        again = DownloadTask.from_dict(task.to_dict())
        assert again.auto_folder == "channel"
