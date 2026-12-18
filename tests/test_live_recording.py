"""
Tests for live stream recording (1.4.0).

All offline. YoutubeDL is replaced by a fake, and FFmpeg by a fake process.
Nothing downloads. They check:

- the yt-dlp options of each mode (now, from the start, waiting, maximum length),
- Stop keeps the file (clean end, and the rename when yt-dlp ends with an error),
- the waiting state and Cancel while waiting,
- the new task fields and old queue files,
- the progress, Queue and "Now downloading" texts.
"""

import io
import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QMainWindow

from src.backend import yt_dlp_wrapper as mod
from src.backend.config_manager import ConfigManager
from src.backend.download_options import (
    LIVE_MAX_MINUTES_CHOICES,
    LIVE_WAIT_RETRY_SECONDS,
    DownloadOptions,
    build_ydl_opts,
    supports_live_from_start,
    valid_live_max_minutes,
)
from src.backend.download_worker import DownloadWorker, download_options_for
from src.backend.live_recording import (
    LiveSession,
    bind_session,
    finalize_part_file,
    install_process_tracker,
    wait_plan,
)
from src.backend.progress_handler import ProgressHandler
from src.backend.queue_manager import QueueManager
from src.models.download_task import DownloadTask, TaskStatus
from src.models.video_info import VideoInfo
from src.ui.download_tab import DownloadTab
from src.ui.live_text import live_waiting_text
from src.ui.now_downloading import DownloadRow
from src.utils.translations import TRANSLATIONS, get_translation_manager, tr

YOUTUBE = "https://www.youtube.com/watch?v=abc123"
OTHER = "https://video.example/live/1"
OUT = "downloads"


def _options(url=YOUTUBE, **kwargs):
    return DownloadOptions(url, OUT, "bv*+ba/best", **kwargs)


@pytest.fixture(autouse=True)
def english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


# ---------- yt-dlp options of each mode ----------


class TestOptions:
    def test_normal_download_has_no_live_options(self):
        opts = build_ydl_opts(_options())
        assert "wait_for_video" not in opts
        assert "live_from_start" not in opts

    def test_record_from_now_waits_for_the_stream(self):
        opts = build_ydl_opts(_options(live_stream=True))
        assert opts["wait_for_video"] == LIVE_WAIT_RETRY_SECONDS
        assert "live_from_start" not in opts

    def test_record_from_the_start_on_youtube(self):
        opts = build_ydl_opts(_options(live_stream=True, live_from_start=True))
        assert opts["live_from_start"] is True
        assert opts["wait_for_video"] == LIVE_WAIT_RETRY_SECONDS

    @pytest.mark.parametrize("url", [OTHER, "https://youtube.com.example.net/watch?v=1"])
    def test_from_the_start_is_ignored_on_other_sites(self, url):
        opts = build_ydl_opts(_options(url, live_stream=True, live_from_start=True))
        assert "live_from_start" not in opts
        assert "wait_for_video" in opts

    def test_from_the_start_needs_live_mode(self):
        assert "live_from_start" not in build_ydl_opts(_options(live_from_start=True))

    def test_maximum_length_is_not_a_yt_dlp_option(self):
        with_limit = build_ydl_opts(_options(live_stream=True, live_max_seconds=1800))
        assert with_limit == build_ydl_opts(_options(live_stream=True))

    def test_retry_interval_is_sensible(self):
        shortest, longest = LIVE_WAIT_RETRY_SECONDS
        assert 30 <= shortest <= longest <= 600

    def test_options_json_stays_serialisable(self):
        import json

        json.dumps(build_ydl_opts(_options(live_stream=True, live_from_start=True)), default=str)

    def test_max_length_choices(self):
        assert LIVE_MAX_MINUTES_CHOICES == (0, 30, 60, 120, 240)
        assert valid_live_max_minutes(60) == 60
        for bad in (-1, 45, True, "60", None, 1.5):
            assert valid_live_max_minutes(bad) == 0

    def test_from_the_start_is_for_youtube_only(self):
        assert supports_live_from_start(YOUTUBE)
        assert supports_live_from_start("https://youtu.be/abc")
        assert not supports_live_from_start(OTHER)
        assert not supports_live_from_start("https://www.tiktok.com/live")

    def test_task_to_options(self):
        task = DownloadTask(YOUTUBE, OUT, "720p", live_mode=True, live_from_start=True, live_max_minutes=120)
        options = download_options_for(task)
        assert options.live_stream and options.live_from_start
        assert options.live_max_seconds == 7200

    def test_task_to_options_drops_from_start_on_other_sites(self):
        task = DownloadTask(OTHER, OUT, "720p", live_mode=True, live_from_start=True, live_max_minutes=45)
        options = download_options_for(task)
        assert options.live_stream
        assert not options.live_from_start
        assert options.live_max_seconds == 0  # 45 is not a choice

    def test_old_task_is_a_normal_download(self):
        options = download_options_for(DownloadTask(YOUTUBE, OUT, "720p"))
        assert not options.live_stream
        assert options.live_max_seconds == 0


# ---------- waiting rule ----------


class TestWaitPlan:
    def test_waits_until_the_planned_start_inside_the_range(self):
        seconds, scheduled = wait_plan({"release_timestamp": 1000 + 120}, (60, 300), 1000)
        assert seconds == 120
        assert scheduled == 1120

    def test_far_start_is_checked_again_after_the_longest_wait(self):
        assert wait_plan({"release_timestamp": 10**6}, (60, 300), 0)[0] == 300

    def test_near_or_past_start_waits_at_least_the_shortest_wait(self):
        assert wait_plan({"release_timestamp": 1005}, (60, 300), 1000)[0] == 60
        assert wait_plan({"release_timestamp": 500}, (60, 300), 1000)[0] == 60

    def test_unknown_start(self):
        assert wait_plan({}, (60, 300), 1000) == (60, None)
        assert wait_plan({"release_timestamp": "soon"}, (60, 300), 1000) == (60, None)
        assert wait_plan(None, (60, 300), 1000) == (60, None)


# ---------- keeping a partial file ----------


class TestFinalizePartFile:
    def test_renames_the_part_file(self, tmp_path):
        part = tmp_path / "Clip.mp4.part"
        part.write_bytes(b"data")
        kept = finalize_part_file(str(part))
        assert kept == str(tmp_path / "Clip.mp4")
        assert os.path.isfile(kept) and not part.exists()

    def test_never_overwrites(self, tmp_path):
        (tmp_path / "Clip.mp4").write_bytes(b"old")
        part = tmp_path / "Clip.mp4.part"
        part.write_bytes(b"new")
        kept = finalize_part_file(str(part))
        assert kept == str(tmp_path / "Clip (1).mp4")
        assert (tmp_path / "Clip.mp4").read_bytes() == b"old"

    def test_mpegts_gets_a_ts_extension(self, tmp_path):
        part = tmp_path / "Clip.mp4.part"
        part.write_bytes(b"data")
        assert finalize_part_file(str(part), ".ts") == str(tmp_path / "Clip.ts")

    @pytest.mark.parametrize("name", ["Clip.mp4", "missing.mp4.part", ""])
    def test_nothing_to_keep(self, tmp_path, name):
        path = str(tmp_path / name) if name else ""
        if name == "Clip.mp4":
            (tmp_path / name).write_bytes(b"data")
        assert finalize_part_file(path) is None

    def test_empty_file_is_not_kept(self, tmp_path):
        part = tmp_path / "Clip.mp4.part"
        part.write_bytes(b"")
        assert finalize_part_file(str(part)) is None


# ---------- live session ----------


class _FakeStdin(io.BytesIO):
    def flush(self):
        super().flush()


class _FakeProcess:
    def __init__(self, args):
        self.args = args
        self.stdin = _FakeStdin()
        self.terminated = False

    def terminate(self):
        self.terminated = True


class TestLiveSession:
    def test_stop_asks_ffmpeg_to_quit_cleanly(self):
        session = LiveSession()
        process = _FakeProcess(["ffmpeg", "-f", "mpegts", "file:/x/Clip.mp4.part"])
        session.note_process(process)
        assert session.recording
        session.request_stop()
        assert process.stdin.getvalue() == b"q"
        assert session.stop_requested
        session.close()

    def test_stop_before_ffmpeg_starts_quits_it_at_once(self):
        session = LiveSession()
        session.request_stop()
        process = _FakeProcess(["ffmpeg", "file:/x/Clip.mp4.part"])
        session.note_process(process)
        assert process.stdin.getvalue() == b"q"
        session.close()

    def test_a_process_without_stdin_is_ended(self):
        session = LiveSession()
        process = _FakeProcess(["ffmpeg", "file:/x/Clip.mp4.part"])
        process.stdin = None
        session.note_process(process)
        session.request_stop()
        assert process.terminated
        session.close()

    def test_part_file_names_come_from_the_ffmpeg_command(self):
        session = LiveSession()
        session.note_process(_FakeProcess(["ffmpeg", "-f", "mpegts", "file:/x/Clip.mp4.part"]))
        assert session.part_path == "/x/Clip.mp4.part"
        assert session.final_path == "/x/Clip.mp4"
        assert session.mpegts
        session.close()

    def test_part_file_names_come_from_progress_reports(self):
        session = LiveSession()
        session.note_hook({"status": "downloading", "tmpfilename": "/x/a.part", "filename": "/x/a.mp4"})
        assert (session.part_path, session.final_path) == ("/x/a.part", "/x/a.mp4")
        assert session.recording
        session.close()

    def test_maximum_length_stops_the_recording(self):
        now = [100.0]
        logs = []
        session = LiveSession(max_seconds=1800, monotonic=lambda: now[0], log=logs.append, interval=3600)
        process = _FakeProcess(["ffmpeg", "file:/x/Clip.mp4.part"])
        session.note_process(process)
        now[0] += 1799
        session.check_once()
        assert not session.stop_requested
        now[0] += 1
        session.check_once()
        assert session.stop_requested and session.limit_reached
        assert process.stdin.getvalue() == b"q"
        assert logs == [tr("live_log_limit_reached")]
        session.close()

    def test_no_limit_never_stops(self):
        now = [0.0]
        session = LiveSession(monotonic=lambda: now[0], interval=3600)
        session.note_process(_FakeProcess(["ffmpeg", "file:/x/Clip.mp4.part"]))
        now[0] += 10**6
        session.check_once()
        assert not session.stop_requested
        session.close()

    def test_reports_elapsed_time_and_size(self, tmp_path):
        part = tmp_path / "Clip.mp4.part"
        part.write_bytes(b"x" * 2048)
        now = [10.0]
        reports = []
        session = LiveSession(emit=reports.append, monotonic=lambda: now[0], interval=3600)
        session.note_process(_FakeProcess(["ffmpeg", f"file:{part}"]))
        now[0] += 65
        session.check_once()
        assert reports[-1]["status"] == "downloading"
        assert reports[-1]["live"] is True
        assert reports[-1]["elapsed"] == 65
        assert reports[-1]["downloaded_bytes"] == 2048
        session.close()

    def test_waiting_report(self):
        reports = []
        LiveSession(emit=reports.append).report_waiting(1234.0, 42.5)
        assert reports == [{"status": "waiting", "live": True, "scheduled_start": 1234.0, "remaining": 42.5}]


class _BasePopen:
    """Stands in for yt-dlp's Popen."""

    def __init__(self, args, *remaining, **kwargs):
        self.args = args


class TestProcessTracker:
    def _module(self):
        return SimpleNamespace(Popen=type("Popen", (_BasePopen,), {}))

    def test_ffmpeg_of_the_session_thread_is_reported(self):
        external = self._module()
        install_process_tracker(external)
        session = LiveSession()
        bind_session(session)
        try:
            external.Popen(["/usr/bin/ffmpeg", "-i", "x", "file:/x/a.mp4.part"])
            assert session.recording
            assert session.part_path == "/x/a.mp4.part"
        finally:
            bind_session(None)
            session.close()

    def test_other_programs_and_other_threads_are_not_reported(self):
        external = self._module()
        install_process_tracker(external)
        session = LiveSession()
        bind_session(session)
        try:
            external.Popen(["aria2c", "file:/x/a.mp4.part"])
            assert not session.recording
            threading.Thread(target=lambda: external.Popen(["ffmpeg", "file:/x/a.mp4.part"])).start()
            time.sleep(0.1)
            assert not session.recording
        finally:
            bind_session(None)
            session.close()

    def test_without_a_session_nothing_happens(self):
        external = self._module()
        install_process_tracker(external)
        external.Popen(["ffmpeg", "file:/x/a.mp4.part"])

    def test_installing_twice_wraps_once(self):
        external = self._module()
        install_process_tracker(external)
        first = external.Popen
        install_process_tracker(external)
        assert external.Popen is first


# ---------- the wrapper, with a fake YoutubeDL ----------


class _FakeYDL:
    """Fake YoutubeDL. ``extract`` is called as extract(ydl, url) for a download."""

    extract = None

    def __init__(self, params=None):
        self.params = params or {}
        self._write_subtitles = lambda info, filename: []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def add_post_processor(self, pp, when="post_process"):
        pass

    def report_warning(self, msg):
        pass

    def extract_info(self, url, download=True):
        return type(self).extract(self, url)

    def hook(self, data):
        for progress_hook in self.params["progress_hooks"]:
            progress_hook(data)


@pytest.fixture
def wrapper_env(monkeypatch, tmp_path):
    monkeypatch.setattr(mod, "YoutubeDL", _FakeYDL)
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_ffmpeg_location", lambda self: "/opt/ffmpeg")
    monkeypatch.setattr(mod.YtDlpWrapper, "_get_deno_location", lambda self: None)
    monkeypatch.setattr(mod, "install_process_tracker", lambda module: None)
    logs = []
    progress = []
    wrapper = mod.YtDlpWrapper(progress_callback=progress.append, log_callback=logs.append)
    return SimpleNamespace(wrapper=wrapper, logs=logs, progress=progress, out=tmp_path)


def _download(env, **kwargs):
    return env.wrapper.download(DownloadOptions(YOUTUBE, str(env.out), "bv*+ba/best", **kwargs))


def _part(ydl, name="Clip_720p.mp4", content=b"stream"):
    folder = os.path.dirname(ydl.params["outtmpl"])
    final = os.path.join(folder, name)
    with open(final + ".part", "wb") as f:
        f.write(content)
    return final + ".part", final


class TestStopKeepsTheFile:
    def test_stop_ends_cleanly_and_yt_dlp_finishes_the_file(self, wrapper_env):
        """Normal case: yt-dlp ends a live download without an error after Stop."""

        def extract(ydl, url):
            part, final = _part(ydl)
            ydl.hook({"status": "downloading", "tmpfilename": part, "filename": final, "downloaded_bytes": 6})
            wrapper_env.wrapper.cancel_download()  # the Stop button
            # yt-dlp stops the loop, merges and finishes the file
            os.replace(part, final)
            return {"id": "x", "title": "Live", "requested_downloads": [{"filepath": final}]}

        _FakeYDL.extract = staticmethod(extract)
        assert _download(wrapper_env, live_stream=True) is True
        wrapper = wrapper_env.wrapper
        assert wrapper.recording_kept
        assert wrapper.last_error is None
        assert [os.path.basename(p) for p in wrapper.last_output_files] == ["Clip_720p.mp4"]
        assert tr("live_log_recording_kept") in wrapper_env.logs

    def test_progress_hook_ends_the_download_with_keyboard_interrupt_after_stop(self, wrapper_env):
        """The hook raises what yt-dlp treats as a normal end of a live download."""
        raised = []

        def extract(ydl, url):
            part, final = _part(ydl)
            data = {"status": "downloading", "tmpfilename": part, "filename": final}
            ydl.hook(data)
            assert data["live"] is True
            wrapper_env.wrapper.cancel_download()
            ydl.hook({"status": "finished", "filename": final})  # never raises
            try:
                ydl.hook(data)
            except KeyboardInterrupt:
                raised.append(True)
                raise
            return None

        _FakeYDL.extract = staticmethod(extract)
        assert _download(wrapper_env, live_stream=True) is True
        assert raised
        # yt-dlp ended with an interrupt and no file: the .part file is renamed
        assert wrapper_env.wrapper.recording_kept
        assert os.path.isfile(wrapper_env.wrapper.last_output_files[0])
        assert not any(name.endswith(".part") for name in os.listdir(wrapper_env.out))

    def test_stop_with_an_error_from_yt_dlp_still_keeps_the_file(self, wrapper_env):
        def extract(ydl, url):
            part, final = _part(ydl)
            ydl.hook({"status": "downloading", "tmpfilename": part, "filename": final})
            wrapper_env.wrapper.cancel_download()
            raise RuntimeError("ffmpeg exited with code 255")

        _FakeYDL.extract = staticmethod(extract)
        assert _download(wrapper_env, live_stream=True) is True
        assert wrapper_env.wrapper.recording_kept
        assert wrapper_env.wrapper.last_error is None
        assert os.path.isfile(wrapper_env.wrapper.last_output_files[0])

    def test_error_without_a_stop_is_a_failure(self, wrapper_env):
        def extract(ydl, url):
            part, final = _part(ydl)
            ydl.hook({"status": "downloading", "tmpfilename": part, "filename": final})
            raise RuntimeError("network down")

        _FakeYDL.extract = staticmethod(extract)
        assert _download(wrapper_env, live_stream=True) is False
        assert not wrapper_env.wrapper.recording_kept
        assert "network down" in wrapper_env.wrapper.last_error

    def test_stop_with_nothing_recorded_counts_as_a_cancel(self, wrapper_env):
        def extract(ydl, url):
            part, final = _part(ydl, content=b"")
            ydl.hook({"status": "downloading", "tmpfilename": part, "filename": final})
            wrapper_env.wrapper.cancel_download()
            return None

        _FakeYDL.extract = staticmethod(extract)
        assert _download(wrapper_env, live_stream=True) is False
        assert not wrapper_env.wrapper.recording_kept
        assert wrapper_env.wrapper.last_error is None

    def test_maximum_length_keeps_the_file_like_stop(self, wrapper_env):
        def extract(ydl, url):
            part, final = _part(ydl)
            ydl.hook({"status": "downloading", "tmpfilename": part, "filename": final})
            wrapper_env.wrapper._live.request_stop()  # what the length limit does
            os.replace(part, final)
            return {"id": "x", "requested_downloads": [{"filepath": final}]}

        _FakeYDL.extract = staticmethod(extract)
        assert _download(wrapper_env, live_stream=True, live_max_seconds=60) is True
        assert wrapper_env.wrapper.recording_kept

    def test_normal_download_cancel_is_unchanged(self, wrapper_env):
        def extract(ydl, url):
            wrapper_env.wrapper.cancel_download()
            ydl.hook({"status": "downloading"})
            return None

        _FakeYDL.extract = staticmethod(extract)
        assert _download(wrapper_env) is False
        assert not wrapper_env.wrapper.recording_kept
        assert wrapper_env.wrapper.last_error is None

    def test_a_download_without_live_mode_has_no_session(self, wrapper_env):
        _FakeYDL.extract = staticmethod(lambda ydl, url: None)
        _download(wrapper_env)
        assert wrapper_env.wrapper._live is None

    def test_from_the_start_on_another_site_is_logged(self, wrapper_env):
        _FakeYDL.extract = staticmethod(lambda ydl, url: None)
        wrapper_env.wrapper.download(
            DownloadOptions(OTHER, str(wrapper_env.out), "best", live_stream=True, live_from_start=True)
        )
        assert tr("live_log_from_start_youtube_only") in wrapper_env.logs

    def test_result_flag_is_reset_for_the_next_download(self, wrapper_env):
        wrapper_env.wrapper._recording_kept = True
        _FakeYDL.extract = staticmethod(lambda ydl, url: None)
        _download(wrapper_env)
        assert not wrapper_env.wrapper.recording_kept


class TestWaiting:
    def _wait_in_download(self, wrapper_env, results):
        def extract(ydl, url):
            # yt-dlp calls this with the info of a stream that has not started
            try:
                ydl._wait_for_video(
                    {"_type": "video", "live_status": "is_upcoming", "release_timestamp": time.time() + 3600}
                )
            except BaseException as e:
                results.append(e)
                raise
            return None

        _FakeYDL.extract = staticmethod(extract)

    def test_wait_is_replaced_and_reports_the_planned_start(self, wrapper_env):
        results = []
        self._wait_in_download(wrapper_env, results)
        timer = threading.Timer(0.3, wrapper_env.wrapper.cancel_download)
        timer.start()
        _download(wrapper_env, live_stream=True)
        timer.join()
        waiting = [d for d in wrapper_env.progress if d["status"] == "waiting"]
        assert waiting
        assert waiting[0]["scheduled_start"] > time.time()
        assert waiting[0]["remaining"] > 0

    def test_cancel_while_waiting_ends_the_download_at_once(self, wrapper_env):
        results = []
        self._wait_in_download(wrapper_env, results)
        timer = threading.Timer(0.2, wrapper_env.wrapper.cancel_download)
        timer.start()
        started = time.monotonic()
        assert _download(wrapper_env, live_stream=True) is False
        timer.join()
        assert time.monotonic() - started < 5  # not the 60 s minimum wait
        assert isinstance(results[0], mod.DownloadCancelled)
        assert not wrapper_env.wrapper.recording_kept
        assert wrapper_env.wrapper.last_error is None

    def test_end_of_the_wait_asks_yt_dlp_to_read_the_page_again(self):
        ydl = SimpleNamespace(params={"wait_for_video": (0.05, 0.05)})
        session = LiveSession()
        mod._make_wait_cancellable(ydl, session)
        with pytest.raises(mod.ReExtractInfo):
            ydl._wait_for_video({"release_timestamp": time.time() + 60})
        session.close()

    def test_no_wait_when_the_stream_has_formats(self):
        ydl = SimpleNamespace(params={"wait_for_video": (60, 300)})
        session = LiveSession()
        mod._make_wait_cancellable(ydl, session)
        assert ydl._wait_for_video({"formats": [{"url": "u"}]}) is None
        assert ydl._wait_for_video({"_type": "playlist"}) is None
        session.close()

    def test_wait_without_info_uses_the_shortest_wait(self):
        """yt-dlp calls the wait with no info after UserNotLive."""
        ydl = SimpleNamespace(params={"wait_for_video": (0.05, 0.05)})
        session = LiveSession()
        mod._make_wait_cancellable(ydl, session)
        with pytest.raises(mod.ReExtractInfo):
            ydl._wait_for_video()
        session.close()


# ---------- the worker ----------


@pytest.fixture
def quiet_worker(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "winsound", None)
    from PySide6.QtWidgets import QApplication

    monkeypatch.setattr(QApplication, "beep", staticmethod(lambda: None))


class _FakeWrapper:
    kept = False
    video_info = None
    result = True
    during_download = None

    def __init__(self, **kwargs):
        self.last_output_files = [os.path.join(os.sep, "downloads", "Live.mp4")]
        self.last_title = "Live"
        self.last_error = None
        self.user_error = None

    @property
    def recording_kept(self):
        return type(self).kept

    def get_video_info(self, url):
        return type(self).video_info

    def download(self, options):
        type(self).options = options
        if type(self).during_download:
            type(self).during_download()  # for example, the user presses Stop
        return type(self).result

    def cancel_download(self):
        pass


@pytest.fixture
def fake_wrapper(monkeypatch, quiet_worker):
    from src.backend import download_worker

    _FakeWrapper.kept = False
    _FakeWrapper.video_info = None
    _FakeWrapper.result = True
    _FakeWrapper.during_download = None
    monkeypatch.setattr(download_worker, "YtDlpWrapper", _FakeWrapper)
    return _FakeWrapper


class TestWorker:
    def test_stop_that_kept_a_file_is_a_completed_download(self, fake_wrapper):
        fake_wrapper.kept = True
        task = DownloadTask(YOUTUBE, os.path.join(os.sep, "downloads"), "720p", live_mode=True)
        worker = DownloadWorker(task)
        completed, failed = [], []
        worker.download_completed.connect(completed.append)
        worker.download_failed.connect(failed.append)
        fake_wrapper.during_download = worker.cancel  # the Stop button, while recording
        worker.run()
        assert task.status == TaskStatus.COMPLETED
        assert completed == ["Live.mp4"]
        assert not failed

    def test_cancel_without_a_kept_file_is_a_cancel(self, fake_wrapper):
        fake_wrapper.result = False
        task = DownloadTask(YOUTUBE, os.path.join(os.sep, "downloads"), "720p", live_mode=True)
        worker = DownloadWorker(task)
        fake_wrapper.during_download = worker.cancel
        worker.run()
        assert task.status == TaskStatus.CANCELLED

    def test_a_live_video_is_recorded_as_a_live_stream(self, fake_wrapper):
        fake_wrapper.video_info = VideoInfo(title="T", url=YOUTUBE, live_status="is_live")
        task = DownloadTask(YOUTUBE, os.path.join(os.sep, "downloads"), "720p")
        DownloadWorker(task).run()
        assert task.live_mode
        assert fake_wrapper.options.live_stream

    def test_a_normal_video_is_not_changed(self, fake_wrapper):
        fake_wrapper.video_info = VideoInfo(title="T", url=YOUTUBE, live_status="not_live")
        task = DownloadTask(YOUTUBE, os.path.join(os.sep, "downloads"), "720p")
        DownloadWorker(task).run()
        assert not task.live_mode
        assert not fake_wrapper.options.live_stream

    def test_waiting_state_goes_to_the_task_and_the_ui(self, quiet_worker):
        task = DownloadTask(YOUTUBE, OUT, "720p", live_mode=True)
        task.start()
        worker = DownloadWorker(task)
        emitted, logs = [], []
        worker.progress_updated.connect(emitted.append)
        worker.log_message.connect(logs.append)
        for remaining in (50, 49):
            worker._on_progress({"status": "waiting", "live": True, "scheduled_start": 5000.0, "remaining": remaining})
        assert task.live_waiting
        assert task.live_scheduled_start == 5000.0
        assert not task.live_recording
        assert [d["status"] for d in emitted] == ["waiting", "waiting"]
        assert logs == [tr("live_waiting_status")]  # one log line, not one per second

    def test_recording_shows_time_and_size_without_percent_or_eta(self, quiet_worker):
        task = DownloadTask(YOUTUBE, OUT, "720p", live_mode=True)
        task.start()
        worker = DownloadWorker(task)
        worker._on_progress({"status": "waiting", "live": True, "scheduled_start": None, "remaining": 5})
        worker._on_progress({"status": "downloading", "live": True, "downloaded_bytes": 5000, "elapsed": 90})
        assert not task.live_waiting
        assert task.live_recording
        assert task.live_elapsed == 90
        assert task.file_size == 5000 and task.downloaded_bytes == 5000
        assert task.progress_percent == 0
        assert task.eta_seconds == 0

    def test_end_of_the_task_clears_the_live_state(self):
        for end in (lambda t: t.complete("a.mp4"), lambda t: t.fail("x"), lambda t: t.cancel()):
            task = DownloadTask(YOUTUBE, OUT, "720p", live_mode=True)
            task.live_waiting = task.live_recording = True
            task.live_elapsed = 5
            task.live_scheduled_start = 1.0
            end(task)
            assert not task.live_waiting and not task.live_recording
            assert task.live_elapsed == 0 and task.live_scheduled_start is None


# ---------- progress handler ----------


class TestProgressHandler:
    def test_live_recording_has_no_percent_and_no_eta(self):
        data = ProgressHandler.parse_progress(
            {
                "status": "downloading",
                "live": True,
                "downloaded_bytes": 2048,
                "elapsed": 61,
                "total_bytes": 10,
                "eta": 7,
            }
        )
        assert data["live"] is True
        assert data["percent"] == 0.0 and data["eta"] == 0 and data["total"] == 0
        assert data["downloaded"] == 2048 and data["elapsed"] == 61
        assert "1m 1s" in ProgressHandler.create_progress_message(data)

    def test_waiting(self):
        data = ProgressHandler.parse_progress(
            {"status": "waiting", "live": True, "scheduled_start": 99.0, "remaining": 12.7}
        )
        assert data["status"] == "waiting" and data["live"] is True
        assert data["scheduled_start"] == 99.0 and data["remaining"] == 12
        assert ProgressHandler.create_progress_message(data) == tr("live_waiting_status")

    def test_normal_progress_is_unchanged(self):
        data = ProgressHandler.parse_progress(
            {"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100, "speed": 10, "eta": 5}
        )
        assert data["live"] is False
        assert data["percent"] == 50.0 and data["eta"] == 5


# ---------- models ----------


class TestModels:
    def test_old_queue_file_loads_with_safe_defaults(self):
        old = {"url": YOUTUBE, "output_directory": OUT, "quality": "720p", "max_fps": 30, "retry_count": 1}
        task = DownloadTask.from_dict(old)
        assert (task.live_mode, task.live_from_start, task.live_max_minutes) == (False, False, 0)
        assert not task.live_waiting and not task.live_recording

    def test_live_settings_round_trip_and_state_is_not_stored(self):
        task = DownloadTask(YOUTUBE, OUT, "720p", live_mode=True, live_from_start=True, live_max_minutes=60)
        task.live_waiting = True
        data = task.to_dict()
        assert data["live_mode"] is True and data["live_max_minutes"] == 60
        assert "live_waiting" not in data and "live_elapsed" not in data
        again = DownloadTask.from_dict(data)
        assert (again.live_mode, again.live_from_start, again.live_max_minutes) == (True, True, 60)
        assert not again.live_waiting

    @pytest.mark.parametrize(
        "field,value", [("live_mode", "yes"), ("live_max_minutes", "60"), ("live_max_minutes", -5)]
    )
    def test_bad_values_are_refused(self, field, value):
        data = DownloadTask(YOUTUBE, OUT, "720p").to_dict()
        data[field] = value
        with pytest.raises(ValueError):
            DownloadTask.from_dict(data)

    def test_retry_clears_the_live_state(self):
        task = DownloadTask(YOUTUBE, OUT, "720p", live_mode=True)
        task.live_waiting = True
        task.reset_for_retry()
        assert not task.live_waiting and task.live_mode

    def test_video_info_detects_a_live_stream(self):
        live = VideoInfo.from_yt_dlp_dict({"title": "t", "live_status": "is_upcoming", "release_timestamp": 1700000000})
        assert live.is_live_stream and live.release_timestamp == 1700000000.0
        assert VideoInfo.from_yt_dlp_dict({"title": "t", "is_live": True}).is_live_stream
        for status in ("not_live", "was_live", "post_live"):
            assert not VideoInfo.from_yt_dlp_dict({"title": "t", "live_status": status}).is_live_stream
        assert not VideoInfo.from_yt_dlp_dict({"title": "t"}).is_live_stream
        assert VideoInfo.from_yt_dlp_dict({"title": "t", "release_timestamp": "x"}).release_timestamp is None


# ---------- UI ----------


class TestUi:
    @pytest.fixture
    def tab(self, qtbot, tmp_path):
        out = tmp_path / "downloads"
        out.mkdir()
        manager = ConfigManager(config_path=tmp_path / "config.json")
        manager.load_config()
        manager.update_config(output_directory=str(out), last_url="")
        with patch.object(DownloadTab, "_auto_detect_clipboard_url"):
            tab = DownloadTab(manager, QueueManager(max_concurrent=1))
        win = QMainWindow()
        win.setCentralWidget(tab)
        qtbot.addWidget(win)
        tab.test_window = win
        return tab

    def test_live_options_are_off_until_live_mode(self, tab):
        assert not tab.live_checkbox.isChecked()
        assert not tab.live_from_start_checkbox.isEnabled()
        assert not tab.live_max_combo.isEnabled()
        assert [tab.live_max_combo.itemData(i) for i in range(tab.live_max_combo.count())] == [0, 30, 60, 120, 240]
        assert [tab.live_max_combo.itemText(i) for i in range(tab.live_max_combo.count())] == [
            "Unlimited",
            "30 min",
            "1 h",
            "2 h",
            "4 h",
        ]

    def test_hebrew_hour_labels_use_the_right_words(self, qtbot, tmp_path):
        """1 hour is "שעה" and 2 hours is "שעתיים", never "1 שעות" or "2 שעות"."""
        get_translation_manager().set_language("he")
        manager = ConfigManager(config_path=tmp_path / "config.json")
        manager.load_config()
        manager.update_config(output_directory=str(tmp_path), last_url="")
        with patch.object(DownloadTab, "_auto_detect_clipboard_url"):
            tab = DownloadTab(manager, QueueManager(max_concurrent=1))
        qtbot.addWidget(tab)
        labels = {
            tab.live_max_combo.itemData(i): tab.live_max_combo.itemText(i) for i in range(tab.live_max_combo.count())
        }
        assert labels[30] == "30 דקות"
        assert labels[60] == "שעה"
        assert labels[120] == "שעתיים"
        assert labels[240] == "4 שעות"
        assert not any(text in ("1 שעות", "2 שעות") for text in labels.values())

    def test_from_the_start_is_for_youtube_links(self, tab):
        tab.live_checkbox.setChecked(True)
        tab.url_input.setText(OTHER)
        assert tab.live_max_combo.isEnabled()
        assert not tab.live_from_start_checkbox.isEnabled()
        tab.url_input.setText(YOUTUBE)
        assert tab.live_from_start_checkbox.isEnabled()

    def test_task_gets_the_live_choices(self, tab):
        tab.live_checkbox.setChecked(True)
        tab.url_input.setText(YOUTUBE)
        tab.live_from_start_checkbox.setChecked(True)
        tab.live_max_combo.setCurrentIndex(tab.live_max_combo.findData(120))
        task = tab._build_task(YOUTUBE, tab.output_input.text())
        assert (task.live_mode, task.live_from_start, task.live_max_minutes) == (True, True, 120)

    def test_other_sites_never_get_from_the_start(self, tab):
        tab.live_checkbox.setChecked(True)
        tab.url_input.setText(YOUTUBE)
        tab.live_from_start_checkbox.setChecked(True)
        task = tab._build_task(OTHER, tab.output_input.text())
        assert task.live_from_start  # the form says so; the options drop it
        assert not download_options_for(task).live_from_start

    def test_normal_task_is_not_live(self, tab):
        task = tab._build_task(YOUTUBE, tab.output_input.text())
        assert (task.live_mode, task.live_from_start, task.live_max_minutes) == (False, False, 0)

    def test_info_of_a_live_video_ticks_live_mode(self, tab, monkeypatch):
        from src.ui import download_tab

        class _Dialog:
            download_requested = SimpleNamespace(connect=lambda f: None)

            def __init__(self, *a, **k):
                pass

            def exec(self):
                return 0

        monkeypatch.setattr(download_tab, "VideoInfoDialog", _Dialog)
        tab._on_info_fetched(VideoInfo(title="T", url=YOUTUBE, live_status="is_live"))
        assert tab.live_checkbox.isChecked()
        assert tab.live_max_combo.isEnabled()

    def test_waiting_row_text_and_bar(self, qtbot):
        task = DownloadTask(YOUTUBE, OUT, "720p", live_mode=True)
        task.start()
        task.live_waiting = True
        row = DownloadRow(task)
        qtbot.addWidget(row)
        row.refresh()
        assert row.speed_label.text() == tr("live_waiting_status")
        assert row.progress_bar.maximum() == 0  # busy bar, no percent
        assert row.percent_label.text() == "" and row.eta_label.text() == ""

    def test_recording_row_shows_time_and_size(self, qtbot):
        task = DownloadTask(YOUTUBE, OUT, "720p", live_mode=True)
        task.start()
        task.live_recording = True
        task.live_elapsed = 125
        task.downloaded_bytes = 5 * 1024 * 1024
        row = DownloadRow(task)
        qtbot.addWidget(row)
        row.refresh()
        text = row.speed_label.text()
        assert "2:05" in text and "5" in text and "MB" in text
        assert row.percent_label.text() == "" and row.eta_label.text() == ""

    def test_waiting_text_with_and_without_a_planned_start(self):
        task = DownloadTask(YOUTUBE, OUT, "720p", live_mode=True)
        assert live_waiting_text(task) == tr("live_waiting_status")
        task.live_scheduled_start = 1_800_000_000.0
        text = live_waiting_text(task)
        assert text.startswith(tr("live_waiting_status")) and "2027" in text

    def test_hebrew_has_every_live_string(self):
        manager = get_translation_manager()
        keys = [k for k in TRANSLATIONS["en"] if k.startswith(("live_", "tooltip_live", "checkbox_live"))]
        keys += ["label_live_max_length", "summary_live"]
        assert len(keys) >= 15
        manager.set_language("he")
        for key in keys:
            assert tr(key) != TRANSLATIONS["en"][key], key
