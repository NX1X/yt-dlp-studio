"""
Tests for the update dialog: the two worker threads, the buttons, the download
confirmation, progress, the result handling per platform and the error boxes.

Nothing is downloaded or started: message boxes, the thread start, Popen,
the browser and the file manager are replaced, and the Downloads folder is a
temporary folder.
"""

import hashlib
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

import src.ui.update_dialog as ud
from src.backend.update_checker import DownloadResult, UpdateCheckResult
from src.ui.update_dialog import DownloadThread, UpdateCheckThread, UpdateDialog, child_process_env, open_web_link
from src.utils.translations import get_translation_manager, tr

PAYLOAD = b"verified-installer-bytes" * 8
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()


@pytest.fixture(autouse=True)
def english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


@pytest.fixture
def boxes(monkeypatch):
    """Record every message box instead of showing it. ``answer`` is the reply to question()."""
    log = types.SimpleNamespace(shown=[], answer=QMessageBox.Yes)
    for kind in ("critical", "warning", "information"):
        monkeypatch.setattr(
            f"src.ui.update_dialog.QMessageBox.{kind}",
            lambda parent, title, text, *a, _kind=kind, **kw: log.shown.append((_kind, title, text)),
        )

    def question(parent, title, text, *a, **kw):
        log.shown.append(("question", title, text))
        return log.answer

    monkeypatch.setattr("src.ui.update_dialog.QMessageBox.question", question)
    return log


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def make_dialog(qtbot, config_manager=None, **info):
    release = {"version": "9.9.9", "download_url": "https://example.org/app.exe", "digest": DIGEST, **info}
    dialog = UpdateDialog(release, config_manager=config_manager)
    qtbot.addWidget(dialog)
    return dialog


def kinds(boxes):
    return [kind for kind, _title, _text in boxes.shown]


# ---------- helpers and threads ----------


def test_child_process_env_drops_pyinstaller_variables(monkeypatch):
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", "/tmp/x")
    monkeypatch.setenv("_MEIPASS2", "/tmp/y")
    monkeypatch.setenv("KEEP_ME", "1")
    env = child_process_env()
    assert "_PYI_APPLICATION_HOME_DIR" not in env
    assert "_MEIPASS2" not in env
    assert env["KEEP_ME"] == "1"
    assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


def test_open_web_link_opens_http_and_ignores_other_schemes(monkeypatch):
    opened = []
    monkeypatch.setattr("src.ui.update_dialog.QDesktopServices.openUrl", lambda url: opened.append(url.toString()))
    open_web_link("https://example.org/release")
    open_web_link("file:///etc/passwd")
    open_web_link("javascript:alert(1)")
    assert opened == ["https://example.org/release"]


def test_check_thread_emits_the_result(monkeypatch):
    result = UpdateCheckResult(update_available=True, release_info={"version": "9.9.9"})
    monkeypatch.setattr(ud.UpdateChecker, "check_for_updates", lambda self: result)
    thread = UpdateCheckThread()
    got = []
    thread.check_complete.connect(got.append)
    thread.run()
    assert got == [result]


def test_check_thread_turns_a_crash_into_an_error_result(monkeypatch):
    def boom(self):
        raise RuntimeError("no network")

    monkeypatch.setattr(ud.UpdateChecker, "check_for_updates", boom)
    thread = UpdateCheckThread()
    got = []
    thread.check_complete.connect(got.append)
    thread.run()
    assert got[0].error == "unknown"
    assert got[0].update_available is False


def test_download_thread_passes_its_arguments_and_forwards_progress(monkeypatch):
    seen = {}

    def fake_download(self, url, path, expected_digest="", progress_callback=None):
        seen.update(url=url, path=path, digest=expected_digest)
        progress_callback(5, 10)
        return DownloadResult(success=True, file_path=path)

    monkeypatch.setattr(ud.UpdateChecker, "download_update", fake_download)
    thread = DownloadThread("https://example.org/a.exe", "/tmp/a.exe", expected_digest="abc")
    progress, done = [], []
    thread.progress.connect(lambda d, t: progress.append((d, t)))
    thread.download_complete.connect(done.append)
    thread.run()
    assert seen == {"url": "https://example.org/a.exe", "path": "/tmp/a.exe", "digest": "abc"}
    assert progress == [(5, 10)]
    assert done[0].success is True


# ---------- layout ----------


def test_dialog_shows_versions_links_and_fallback_notes(qtbot):
    dialog = make_dialog(qtbot, html_url="https://example.org/release")
    assert "example.org/release" in dialog.links_label.text()
    assert "studio.nx1xlab.dev" in dialog.links_label.text()
    assert tr("text_no_release_notes") in dialog.notes_text.toPlainText()
    assert dialog.progress_bar.isHidden()
    assert dialog.status_label.isHidden()


def test_link_clicks_go_through_the_web_link_guard(qtbot, monkeypatch):
    dialog = make_dialog(qtbot)
    opened = []
    monkeypatch.setattr("src.ui.update_dialog.QDesktopServices.openUrl", lambda url: opened.append(url.toString()))
    dialog.links_label.linkActivated.emit("https://example.org/page")
    dialog.links_label.linkActivated.emit("file:///etc/passwd")
    assert opened == ["https://example.org/page"]


# ---------- skip and later ----------


def test_skip_saves_the_version_and_closes(qtbot):
    config = MagicMock()
    dialog = make_dialog(qtbot, config_manager=config)
    dialog.skip_btn.click()
    config.update_config.assert_called_once_with(skipped_update_version="9.9.9")
    assert dialog.result() == dialog.DialogCode.Rejected


def test_skip_without_a_config_manager_just_closes(qtbot):
    dialog = make_dialog(qtbot)
    dialog.skip_btn.click()
    assert dialog.result() == dialog.DialogCode.Rejected


def test_remind_me_later_closes_without_saving(qtbot):
    config = MagicMock()
    dialog = make_dialog(qtbot, config_manager=config)
    dialog.later_btn.click()
    config.update_config.assert_not_called()
    assert dialog.result() == dialog.DialogCode.Rejected


# ---------- starting the download ----------


def test_download_without_a_url_warns(qtbot, boxes, home):
    dialog = make_dialog(qtbot, download_url="")
    dialog.download_btn.click()
    assert kinds(boxes) == ["warning"]
    assert boxes.shown[0][2] == tr("msg_no_download_url")
    assert dialog.download_thread is None


def test_download_refuses_a_path_outside_downloads(qtbot, boxes, home, monkeypatch):
    dialog = make_dialog(qtbot)
    monkeypatch.setattr("src.ui.update_dialog.safe_asset_filename", lambda name: "sub/../../x.exe")
    dialog.release_info["asset_name"] = "anything"
    dialog.download_btn.click()
    assert kinds(boxes) == ["warning"]
    assert dialog.download_thread is None


def test_declining_the_confirmation_starts_nothing(qtbot, boxes, home, monkeypatch):
    dialog = make_dialog(qtbot, asset_name="App-9.9.9.exe", size=3 * 1024 * 1024)
    monkeypatch.setattr(ud.DownloadThread, "start", MagicMock())
    boxes.answer = QMessageBox.No
    dialog.download_btn.click()
    assert kinds(boxes) == ["question"]
    assert "3.0 MB" in boxes.shown[0][2]
    assert "App-9.9.9.exe" in boxes.shown[0][2]
    assert dialog.download_thread is None
    assert dialog.download_btn.isEnabled()


def test_confirming_starts_the_thread_and_locks_the_buttons(qtbot, boxes, home, monkeypatch):
    start = MagicMock()
    monkeypatch.setattr(ud.DownloadThread, "start", start)
    dialog = make_dialog(qtbot, asset_name="App-9.9.9.exe")
    dialog.show()
    dialog.download_btn.click()
    start.assert_called_once()
    thread = dialog.download_thread
    assert thread.download_url == "https://example.org/app.exe"
    assert thread.output_path == str(home / "Downloads" / "App-9.9.9.exe")
    assert thread.expected_digest == DIGEST
    assert (home / "Downloads").is_dir()
    assert not dialog.download_btn.isEnabled()
    assert not dialog.skip_btn.isEnabled()
    assert not dialog.later_btn.isEnabled()
    assert dialog.progress_bar.isVisible()
    assert dialog.status_label.text() == tr("text_downloading_update")
    assert tr("text_unknown_size") in boxes.shown[0][2]


@pytest.mark.parametrize(
    "os_name, expected",
    [("nt", "YT-DLP-Studio-9.9.9.exe"), ("posix", "yt-dlp-studio-9.9.9-Linux.tar.gz")],
)
def test_default_file_name_depends_on_the_platform(qtbot, boxes, home, monkeypatch, os_name, expected):
    monkeypatch.setattr(ud.DownloadThread, "start", MagicMock())
    monkeypatch.setattr("src.ui.update_dialog.os", types.SimpleNamespace(name=os_name, environ={}))
    dialog = make_dialog(qtbot)
    dialog.download_btn.click()
    assert dialog.download_thread.output_path == str(home / "Downloads" / expected)


# ---------- progress ----------


def test_progress_updates_bar_and_text(qtbot):
    dialog = make_dialog(qtbot)
    dialog._on_progress(1024 * 1024, 4 * 1024 * 1024)
    assert dialog.progress_bar.value() == 25
    text = dialog.status_label.text()
    assert "1.0 MB" in text
    assert "4.0 MB" in text
    assert "25%" in text


def test_progress_with_an_unknown_total_changes_nothing(qtbot):
    dialog = make_dialog(qtbot)
    before = dialog.progress_bar.value()
    dialog._on_progress(500, 0)
    assert dialog.progress_bar.value() == before
    assert dialog.status_label.text() == ""


# ---------- download result: errors ----------


def test_verify_failure_shows_both_digests(qtbot, boxes):
    dialog = make_dialog(qtbot)
    dialog._on_download_finished(
        DownloadResult(success=False, error="verify_failed", expected_digest="aaa", actual_digest="bbb")
    )
    assert kinds(boxes) == ["critical"]
    assert "aaa" in boxes.shown[0][2]
    assert "bbb" in boxes.shown[0][2]
    assert dialog.status_label.text() == tr("text_download_failed")
    assert dialog.download_btn.isEnabled()


def test_missing_digest_warns_with_the_path(qtbot, boxes):
    dialog = make_dialog(qtbot)
    dialog._on_download_finished(DownloadResult(success=False, error="no_digest", file_path="/x/app.exe"))
    assert kinds(boxes) == ["warning"]
    assert "/x/app.exe" in boxes.shown[0][2]


def test_other_failures_offer_a_retry_message(qtbot, boxes):
    dialog = make_dialog(qtbot)
    dialog._on_download_finished(DownloadResult(success=False, error="download_failed"))
    assert kinds(boxes) == ["critical"]
    assert boxes.shown[0][2] == tr("msg_download_failed_retry")


# ---------- download result: Linux ----------


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr("src.ui.update_dialog.os", types.SimpleNamespace(name="posix", environ={}))
    popen = MagicMock()
    monkeypatch.setattr("src.ui.update_dialog.subprocess.Popen", popen)
    return popen


@pytest.mark.parametrize(
    "kind, key",
    [
        ("appimage", "msg_download_verified_reveal_appimage"),
        ("package", "msg_download_verified_reveal_package"),
        ("archive", "msg_download_verified_reveal"),
    ],
)
def test_linux_reveals_the_file_when_the_user_agrees(qtbot, boxes, linux, kind, key):
    dialog = make_dialog(qtbot, update_kind=kind)
    dialog._on_download_finished(DownloadResult(success=True, file_path="/dl/app.bin"))
    assert boxes.shown[0][2] == tr(key, path="/dl/app.bin")
    # The folder is str(Path(...).parent): "\\dl" when the test runs on Windows.
    linux.assert_called_once_with(["xdg-open", str(Path("/dl/app.bin").parent)])
    assert dialog.result() == dialog.DialogCode.Accepted
    assert dialog.status_label.text() == tr("text_download_verified")


def test_linux_says_where_the_file_is_when_the_user_declines(qtbot, boxes, linux):
    dialog = make_dialog(qtbot, update_kind="appimage")
    boxes.answer = QMessageBox.No
    dialog._on_download_finished(DownloadResult(success=True, file_path="/dl/app.AppImage"))
    linux.assert_not_called()
    assert kinds(boxes) == ["question", "information"]
    assert boxes.shown[1][2] == tr("msg_installer_saved", path="/dl/app.AppImage")
    assert dialog.result() == dialog.DialogCode.Accepted


def test_reveal_failure_still_tells_the_user_the_path(qtbot, boxes, linux):
    linux.side_effect = OSError("no xdg-open")
    dialog = make_dialog(qtbot)
    dialog._reveal_in_file_manager("/dl/app.bin")
    assert kinds(boxes) == ["information"]
    assert "/dl/app.bin" in boxes.shown[0][2]


def test_reveal_on_windows_uses_the_explorer(qtbot, boxes, monkeypatch):
    opened = []
    fake_os = types.SimpleNamespace(name="nt", environ={}, startfile=opened.append)
    monkeypatch.setattr("src.ui.update_dialog.os", fake_os)
    dialog = make_dialog(qtbot)
    dialog._reveal_in_file_manager(str(Path("/dl") / "app.zip"))
    assert opened == [str(Path("/dl"))]
    assert kinds(boxes) == ["information"]


# ---------- download result: Windows ----------


@pytest.fixture
def windows(monkeypatch):
    opened = []
    fake_os = types.SimpleNamespace(name="nt", environ={}, startfile=opened.append)
    monkeypatch.setattr("src.ui.update_dialog.os", fake_os)
    return opened


def test_windows_zip_is_revealed_never_run(qtbot, boxes, windows):
    dialog = make_dialog(qtbot, update_kind="installer")
    dialog._handle_verified_download("C:/dl/app.zip")
    assert windows
    assert dialog.result() == dialog.DialogCode.Accepted


def test_windows_unknown_kind_is_revealed_never_run(qtbot, boxes, windows):
    dialog = make_dialog(qtbot, update_kind="mystery")
    dialog._handle_verified_download("C:/dl/app.exe")
    assert windows
    assert dialog.result() == dialog.DialogCode.Accepted


def test_installer_on_a_portable_copy_is_saved_not_run(qtbot, boxes, windows, monkeypatch):
    monkeypatch.setattr("src.ui.update_dialog.is_installed_copy", lambda: False)
    dialog = make_dialog(qtbot, update_kind="installer")
    run = MagicMock()
    dialog._run_installer_silent = run
    dialog._handle_verified_download("C:/dl/Setup.exe")
    run.assert_not_called()
    assert kinds(boxes) == ["information"]
    assert dialog.result() == dialog.DialogCode.Accepted


def test_installer_on_an_installed_copy_runs_when_the_user_agrees(qtbot, boxes, windows, monkeypatch):
    monkeypatch.setattr("src.ui.update_dialog.is_installed_copy", lambda: True)
    dialog = make_dialog(qtbot, update_kind="installer")
    run = MagicMock()
    dialog._run_installer_silent = run
    dialog._handle_verified_download("C:/dl/Setup.exe")
    run.assert_called_once_with("C:/dl/Setup.exe")
    assert "9.9.9" in boxes.shown[0][2]


def test_installer_on_an_installed_copy_is_saved_when_the_user_declines(qtbot, boxes, windows, monkeypatch):
    monkeypatch.setattr("src.ui.update_dialog.is_installed_copy", lambda: True)
    dialog = make_dialog(qtbot, update_kind="installer")
    run = MagicMock()
    dialog._run_installer_silent = run
    boxes.answer = QMessageBox.No
    dialog._handle_verified_download("C:/dl/Setup.exe")
    run.assert_not_called()
    assert kinds(boxes) == ["question", "information"]
    assert dialog.result() == dialog.DialogCode.Accepted


def test_portable_update_starts_when_the_user_agrees(qtbot, boxes, windows):
    dialog = make_dialog(qtbot, update_kind="portable")
    launch = MagicMock()
    dialog._launch_and_quit = launch
    dialog._handle_verified_download("C:/dl/App.exe")
    launch.assert_called_once_with(["C:/dl/App.exe"])


def test_portable_update_is_saved_when_the_user_declines(qtbot, boxes, windows):
    dialog = make_dialog(qtbot, update_kind="portable")
    launch = MagicMock()
    dialog._launch_and_quit = launch
    boxes.answer = QMessageBox.No
    dialog._handle_verified_download("C:/dl/App.exe")
    launch.assert_not_called()
    assert boxes.shown[1][2] == tr("msg_portable_update_saved", path="C:/dl/App.exe")
    assert dialog.result() == dialog.DialogCode.Accepted


# ---------- launching ----------


def test_launch_on_windows_uses_detached_flags_and_quits(qtbot, boxes, monkeypatch, tmp_path):
    exe = tmp_path / "App.exe"
    exe.write_bytes(PAYLOAD)
    monkeypatch.setattr("src.ui.update_dialog.os", types.SimpleNamespace(name="nt", environ={}))
    popen = MagicMock()
    monkeypatch.setattr("src.ui.update_dialog.subprocess.Popen", popen)
    quit_app = MagicMock()
    monkeypatch.setattr(QApplication.instance(), "quit", quit_app)
    dialog = make_dialog(qtbot)
    dialog._launch_and_quit([str(exe)])
    assert popen.call_args.args[0] == [str(exe)]
    assert popen.call_args.kwargs["creationflags"] != 0
    assert "shell" not in popen.call_args.kwargs
    quit_app.assert_called_once()


def test_launch_of_an_unreadable_file_is_refused(qtbot, boxes, monkeypatch, tmp_path):
    popen = MagicMock()
    monkeypatch.setattr("src.ui.update_dialog.subprocess.Popen", popen)
    dialog = make_dialog(qtbot)
    dialog._launch_and_quit([str(tmp_path / "missing.exe")])
    popen.assert_not_called()
    assert kinds(boxes) == ["critical"]
    assert "unreadable" in boxes.shown[0][2]
