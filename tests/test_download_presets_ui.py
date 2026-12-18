"""
Tests for the Presets row of the Download tab.

Dialogs and file pickers are replaced with stubs, so no test waits for a
click. The config lives in a tmp folder; nothing downloads.
"""

import json
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QDialog, QMainWindow, QMessageBox

import src.backend.queue_manager as qm_module
from src.backend.config_manager import ConfigManager
from src.backend.download_presets import FILE_FORMAT, MAX_PRESETS, DownloadPreset, load_presets
from src.backend.queue_manager import QueueManager
from src.ui import download_presets_bar as bar_module
from src.ui.download_tab import DownloadTab
from src.utils.translations import get_translation_manager, tr

SECRET_PROXY = "socks5://user:secret-password@proxy.example.net:1080"


@pytest.fixture(autouse=True)
def force_english_ui():
    get_translation_manager().set_language("en")
    yield
    get_translation_manager().set_language("en")


@pytest.fixture(autouse=True)
def fake_worker(monkeypatch):
    monkeypatch.setattr(qm_module, "DownloadWorker", lambda task: MagicMock(task=task))


@pytest.fixture
def config_manager(tmp_path):
    out = tmp_path / "downloads"
    out.mkdir()
    manager = ConfigManager(config_path=tmp_path / "config.json")
    manager.load_config()
    manager.update_config(output_directory=str(out), last_url="")
    return manager


@pytest.fixture
def tab(qtbot, config_manager):
    with patch.object(DownloadTab, "_auto_detect_clipboard_url"):
        tab = DownloadTab(config_manager, QueueManager(max_concurrent=1))
    win = QMainWindow()
    win.setCentralWidget(tab)
    qtbot.addWidget(win)
    tab.test_window = win  # keeps the window (and the tab) alive
    return tab


@pytest.fixture
def boxes(monkeypatch):
    """Record message boxes; questions answer Yes unless changed."""

    class Calls(list):
        pass

    calls = Calls()
    answer = {"value": QMessageBox.Yes}

    def record(kind):
        def show(_parent, title, text, *args, **kwargs):
            calls.append((kind, title, text))
            return answer["value"] if kind == "question" else QMessageBox.Ok

        return show

    for kind in ("information", "warning", "critical", "question"):
        monkeypatch.setattr(bar_module.QMessageBox, kind, record(kind))
    calls.answer = answer
    return calls


def _save(tab, monkeypatch, name, include_folder=False):
    results = iter([QDialog.Accepted, QDialog.Rejected])
    monkeypatch.setattr(bar_module.SavePresetDialog, "exec", lambda self: next(results))
    monkeypatch.setattr(bar_module.SavePresetDialog, "values", lambda self: (name, include_folder))
    tab.presets_bar.save_current()


def _set_audio_choices(tab):
    tab.download_type_combo.setCurrentIndex(tab.download_type_combo.findData("audio"))
    tab.quality_combo.setCurrentIndex(tab.quality_combo.findData("Audio 192kbps"))
    tab.audio_format_combo.setCurrentIndex(tab.audio_format_combo.findData("FLAC (Lossless)"))
    tab.subtitles_checkbox.setChecked(True)
    tab.subtitle_langs_input.setText("en,he")
    tab.thumbnail_checkbox.setChecked(True)
    tab.speed_limit_spinbox.setValue(700)


class TestLayout:
    def test_row_is_compact(self, tab):
        bar = tab.presets_bar
        assert bar.combo.itemText(0) == tr("preset_placeholder")
        # Placeholder, "Built-in presets" heading and the four built-ins
        assert bar.combo.count() == 6
        assert bar.menu_button.property("buttonStyle") == "secondary"
        assert [a.text() for a in bar.menu_button.menu().actions() if a.text()] == [
            tr("action_preset_save"),
            tr("action_preset_rename"),
            tr("action_preset_delete"),
            tr("action_preset_export"),
            tr("action_preset_import"),
        ]
        assert not bar.rename_action.isEnabled()
        assert not bar.delete_action.isEnabled()
        assert not bar.export_action.isEnabled()

    def test_hebrew_texts(self, qtbot, config_manager):
        get_translation_manager().set_language("he")
        with patch.object(DownloadTab, "_auto_detect_clipboard_url"):
            tab = DownloadTab(config_manager, QueueManager(max_concurrent=1))
        qtbot.addWidget(tab)
        assert tab.presets_bar.menu_button.text() == "ניהול"
        assert tab.presets_bar.combo.itemText(0).startswith("בחר תבנית")


class TestCaptureAndApply:
    def test_round_trip(self, tab, config_manager):
        _set_audio_choices(tab)
        config_manager.update_config(video_codec_preference="av1", custom_format="")
        preset = tab.capture_preset("Music")
        assert preset.audio_only
        assert preset.quality == "Audio 192kbps"
        assert preset.audio_format == "FLAC (Lossless)"
        assert preset.subtitle_languages == "en,he"
        assert preset.speed_limit == 700
        assert preset.video_codec_preference == "av1"
        assert preset.output_directory == ""

        tab.apply_preset(DownloadPreset(name="Default"))
        assert not tab._is_audio_mode
        assert not tab.subtitles_checkbox.isChecked()
        assert config_manager.get_config().video_codec_preference == "any"

        assert tab.apply_preset(preset)
        assert tab.capture_preset("Music") == preset
        assert config_manager.get_config().video_codec_preference == "av1"

    def test_apply_changes_settings_and_signals(self, tab, config_manager, qtbot):
        preset = DownloadPreset(name="P", filename_template_preset="date_title", audio_codec_preference="opus")
        with qtbot.waitSignal(tab.advanced_options_changed):
            tab.apply_preset(preset)
        config = config_manager.get_config()
        assert config.filename_template_preset == "date_title"
        assert config.audio_codec_preference == "opus"

    def test_apply_keeps_proxy_and_cookies(self, tab, config_manager):
        config_manager.update_config(proxy_url=SECRET_PROXY, cookies_browser="firefox")
        tab.apply_preset(DownloadPreset(name="P"))
        config = config_manager.get_config()
        assert config.proxy_url == SECRET_PROXY
        assert config.cookies_browser == "firefox"

    def test_apply_clears_picked_subtitles(self, tab):
        tab.selected_subtitle_codes = ["de"]
        tab.apply_preset(DownloadPreset(name="P", download_subtitles=True, subtitle_languages="fr"))
        assert tab.selected_subtitle_codes == []

    def test_folder(self, tab, config_manager, tmp_path):
        other = tmp_path / "other"
        other.mkdir()
        assert tab.apply_preset(DownloadPreset(name="P", output_directory=str(other)))
        assert tab.output_input.text() == str(other)
        before = tab.output_input.text()
        assert not tab.apply_preset(DownloadPreset(name="P", output_directory=str(tmp_path / "missing")))
        assert tab.output_input.text() == before

    def test_pick_in_combo_applies(self, tab, config_manager):
        preset = DownloadPreset(name="Music", audio_only=True)
        config_manager.update_config(download_presets=[preset.to_dict()])
        tab.presets_bar.reload()
        index = tab.presets_bar.combo.findData("Music")
        tab.presets_bar.combo.setCurrentIndex(index)
        tab.presets_bar.combo.activated.emit(index)
        assert tab._is_audio_mode


class TestBuiltinPresetsBar:
    def _pick(self, bar, builtin_id):
        index = bar.combo.findData(builtin_id, bar_module.BUILTIN_ROLE)
        assert index > 0
        bar.combo.setCurrentIndex(index)
        bar.combo.activated.emit(index)

    def test_listed_first_in_current_language(self, tab):
        combo = tab.presets_bar.combo
        texts = [combo.itemText(i) for i in range(combo.count())]
        assert texts[1] == tr("preset_group_builtin")
        assert texts[2:] == [
            tr(k)
            for k in (
                "preset_builtin_music",
                "preset_builtin_video",
                "preset_builtin_small",
                "preset_builtin_subtitles",
            )
        ]
        assert not combo.model().item(1).isEnabled()

    def test_hebrew_names(self, qtbot, config_manager):
        get_translation_manager().set_language("he")
        with patch.object(DownloadTab, "_auto_detect_clipboard_url"):
            tab = DownloadTab(config_manager, QueueManager(max_concurrent=1))
        qtbot.addWidget(tab)
        combo = tab.presets_bar.combo
        assert "מוזיקה (MP3 320 kbps)" in combo.itemText(2)

    def test_apply_music(self, tab, config_manager):
        self._pick(tab.presets_bar, "music")
        assert tab._is_audio_mode
        assert tab.embed_cover_checkbox.isChecked()
        assert not tab.thumbnail_checkbox.isChecked()
        assert tab._current_quality() == "Audio 320kbps"

    def test_apply_subtitles(self, tab):
        self._pick(tab.presets_bar, "subtitles")
        assert not tab._is_audio_mode
        assert tab.subtitles_checkbox.isChecked()
        assert tab.subtitle_langs_input.text() == "he,en"
        assert tab.subtitle_mode_combo.currentData() == "both"

    def test_cannot_rename_or_delete(self, tab):
        self._pick(tab.presets_bar, "video")
        assert not tab.presets_bar.rename_action.isEnabled()
        assert not tab.presets_bar.delete_action.isEnabled()
        assert tab.presets_bar.selected_name() is None

    def test_not_stored_or_exported(self, tab, config_manager, monkeypatch, boxes, tmp_path):
        assert config_manager.get_config().download_presets == []
        assert not tab.presets_bar.export_action.isEnabled()
        tab.presets_bar.export_presets()
        assert boxes[-1][0] == "information"
        _save(tab, monkeypatch, "Mine")
        assert tab.presets_bar.export_action.isEnabled()
        path = tmp_path / "out.json"
        monkeypatch.setattr(bar_module.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
        tab.presets_bar.export_presets()
        names = [p["name"] for p in json.loads(path.read_text(encoding="utf-8"))["presets"]]
        assert names == ["Mine"]

    def test_user_preset_with_builtin_name_does_not_clash(self, tab, config_manager, monkeypatch, boxes):
        name = tr("preset_builtin_video")
        _save(tab, monkeypatch, name)
        assert [p.name for p in load_presets(config_manager.get_config())] == [name]
        assert tab.presets_bar.selected_name() == name
        # Picking the built-in still selects the built-in
        self._pick(tab.presets_bar, "video")
        assert tab.presets_bar.selected_name() is None


class TestManage:
    def test_save_and_select(self, tab, config_manager, monkeypatch, boxes):
        _set_audio_choices(tab)
        _save(tab, monkeypatch, "  Music  ")
        presets = load_presets(config_manager.get_config())
        assert [p.name for p in presets] == ["Music"]
        assert presets[0].audio_only
        assert tab.presets_bar.selected_name() == "Music"
        assert tab.presets_bar.rename_action.isEnabled()
        assert boxes == []

    def test_save_with_folder(self, tab, config_manager, monkeypatch, boxes):
        _save(tab, monkeypatch, "With folder", include_folder=True)
        preset = load_presets(config_manager.get_config())[0]
        assert preset.output_directory == config_manager.get_config().output_directory

    def test_save_never_stores_secrets(self, tab, config_manager, monkeypatch, boxes):
        config_manager.update_config(proxy_url=SECRET_PROXY, cookies_browser="firefox", cookies_profile="secret")
        _save(tab, monkeypatch, "P")
        stored = json.dumps(config_manager.get_config().download_presets)
        assert "secret" not in stored
        assert "proxy" not in stored
        assert "cookie" not in stored

    def test_save_same_name_asks(self, tab, config_manager, monkeypatch, boxes):
        _save(tab, monkeypatch, "Music")
        boxes.answer["value"] = QMessageBox.No
        tab.speed_limit_spinbox.setValue(300)
        _save(tab, monkeypatch, "music")
        assert [kind for kind, *_ in boxes] == ["question"]
        assert load_presets(config_manager.get_config())[0].speed_limit == 0

        boxes.answer["value"] = QMessageBox.Yes
        _save(tab, monkeypatch, "music")
        presets = load_presets(config_manager.get_config())
        assert [(p.name, p.speed_limit) for p in presets] == [("music", 300)]

    def test_save_empty_name_warns(self, tab, config_manager, monkeypatch, boxes):
        _save(tab, monkeypatch, "   ")
        assert boxes[0][0] == "warning"
        assert boxes[0][2] == tr("preset_error_name_empty")
        assert load_presets(config_manager.get_config()) == []

    def test_save_limit(self, tab, config_manager, monkeypatch, boxes):
        config_manager.update_config(download_presets=[{"name": f"P{i}"} for i in range(MAX_PRESETS)])
        tab.presets_bar.reload()
        _save(tab, monkeypatch, "One more")
        assert boxes[-1][2] == tr("preset_error_limit", max=MAX_PRESETS)
        assert len(load_presets(config_manager.get_config())) == MAX_PRESETS

    def test_delete(self, tab, config_manager, monkeypatch, boxes):
        _save(tab, monkeypatch, "Music")
        tab.presets_bar.delete_selected()
        assert boxes[-1][0] == "question"
        assert load_presets(config_manager.get_config()) == []
        assert tab.presets_bar.combo.count() == 6

    def test_rename(self, tab, config_manager, monkeypatch, boxes):
        _save(tab, monkeypatch, "Music")
        _save(tab, monkeypatch, "Video")
        tab.presets_bar.combo.setCurrentIndex(tab.presets_bar.combo.findData("Music"))
        names = iter(["Video", "Songs"])
        results = iter([QDialog.Accepted, QDialog.Accepted])

        def fake_exec(dialog):
            from PySide6.QtWidgets import QLineEdit

            dialog.findChild(QLineEdit).setText(next(names))
            return next(results)

        monkeypatch.setattr(bar_module.QDialog, "exec", fake_exec)
        tab.presets_bar.rename_selected()
        # "Video" is taken: a warning, then the second name is used.
        assert boxes[-1][2] == tr("preset_error_name_taken")
        assert [p.name for p in load_presets(config_manager.get_config())] == ["Songs", "Video"]


class TestExportImport:
    def test_export(self, tab, config_manager, monkeypatch, boxes, tmp_path):
        config_manager.update_config(proxy_url=SECRET_PROXY)
        _save(tab, monkeypatch, "Music")
        target = tmp_path / "out.json"
        monkeypatch.setattr(bar_module.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
        tab.presets_bar.export_presets()
        data = json.loads(target.read_text(encoding="utf-8"))
        assert data["format"] == FILE_FORMAT
        assert [p["name"] for p in data["presets"]] == ["Music"]
        assert "secret" not in target.read_text(encoding="utf-8")
        assert boxes[-1][0] == "information"

    def test_export_nothing(self, tab, boxes):
        tab.presets_bar.export_presets()
        assert boxes[-1][2] == tr("msg_preset_export_none")

    def test_export_write_error(self, tab, monkeypatch, boxes, tmp_path):
        _save(tab, monkeypatch, "Music")
        target = tmp_path / "missing-folder" / "out.json"
        monkeypatch.setattr(bar_module.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
        tab.presets_bar.export_presets()
        assert boxes[-1] == ("critical", tr("dialog_preset_export"), tr("msg_preset_export_error"))

    def test_import_appends_number_on_clash(self, tab, config_manager, monkeypatch, boxes, tmp_path):
        _save(tab, monkeypatch, "Music")
        path = tmp_path / "in.json"
        entries = [{"name": "Music", "audio_only": True}, {"name": "Clips", "quality": "9000p"}, 7]
        path.write_text(json.dumps({"format": FILE_FORMAT, "version": 1, "presets": entries}), encoding="utf-8")
        assert tab.presets_bar.import_from_path(str(path)) == 2
        names = [p.name for p in load_presets(config_manager.get_config())]
        assert names == ["Music", "Music (2)", "Clips"]
        kind, _title, text = boxes[-1]
        assert kind == "information"
        assert tr_count_text("msg_preset_imported", 2) in text
        assert tr_count_text("msg_preset_import_renamed", 1) in text
        assert tr_count_text("msg_preset_import_adjusted", 1) in text
        assert tr_count_text("msg_preset_import_skipped", 1, max=MAX_PRESETS) in text

    def test_import_bad_file(self, tab, config_manager, boxes, tmp_path):
        path = tmp_path / "in.json"
        path.write_text("print('hello')", encoding="utf-8")
        assert tab.presets_bar.import_from_path(str(path)) == 0
        assert boxes[-1] == ("warning", tr("dialog_preset_import"), tr("preset_import_not_json"))
        assert load_presets(config_manager.get_config()) == []

    def test_import_nothing_usable(self, tab, boxes, tmp_path):
        path = tmp_path / "in.json"
        path.write_text(json.dumps({"format": FILE_FORMAT, "version": 1, "presets": [{"name": ""}]}), encoding="utf-8")
        assert tab.presets_bar.import_from_path(str(path)) == 0
        assert boxes[-1][0] == "warning"
        assert tr("msg_preset_import_nothing") in boxes[-1][2]

    def test_import_ignores_secret_keys(self, tab, config_manager, boxes, tmp_path):
        config_manager.update_config(proxy_url="")
        path = tmp_path / "in.json"
        entry = {"name": "P", "proxy_url": SECRET_PROXY, "cookies_browser": "firefox"}
        path.write_text(json.dumps({"format": FILE_FORMAT, "version": 1, "presets": [entry]}), encoding="utf-8")
        tab.presets_bar.import_from_path(str(path))
        tab.presets_bar.apply_preset(load_presets(config_manager.get_config())[0])
        config = config_manager.get_config()
        assert config.proxy_url == ""
        assert config.cookies_browser == ""
        assert "secret" not in json.dumps(config.download_presets)


class TestReviewFixes:
    def test_reads_do_not_parse_formats(self, tab, config_manager, monkeypatch, boxes):
        from src.backend.yt_dlp_wrapper import YtDlpWrapper

        _save(tab, monkeypatch, "Music")
        config_manager.update_config(custom_format="bestaudio")
        _save(tab, monkeypatch, "Formats")
        calls = []
        monkeypatch.setattr(YtDlpWrapper, "format_selector_error", staticmethod(lambda spec: calls.append(spec)))
        bar = tab.presets_bar
        bar.refresh()
        bar.combo.setCurrentIndex(bar.combo.findData("Formats"))
        bar.combo.activated.emit(bar.combo.currentIndex())
        bar.presets()
        _save(tab, monkeypatch, "Third")
        assert calls == []
        assert [p.name for p in bar.presets()] == ["Music", "Formats", "Third"]

    def test_import_with_bad_format_does_not_crash(self, tab, config_manager, boxes, tmp_path):
        path = tmp_path / "in.json"
        entry = {"name": "P", "custom_format": "b[asr<1.5.5]", "output_directory": "\\\\host\\share"}
        path.write_text(json.dumps({"format": FILE_FORMAT, "version": 1, "presets": [entry]}), encoding="utf-8")
        assert tab.presets_bar.import_from_path(str(path)) == 1
        preset = load_presets(config_manager.get_config())[0]
        assert preset.custom_format == ""
        assert preset.output_directory == ""
        assert tr_count_text("msg_preset_import_adjusted", 1) in boxes[-1][2]

    def test_folder_change_is_signalled(self, tab, qtbot, tmp_path):
        other = tmp_path / "other"
        other.mkdir()
        with qtbot.waitSignal(tab.output_directory_saved) as blocker:
            tab.apply_preset(DownloadPreset(name="P", output_directory=str(other)))
        assert blocker.args == [str(other)]

    def test_browse_is_signalled(self, tab, qtbot, monkeypatch, tmp_path):
        from src.ui import download_tab as dt_module

        monkeypatch.setattr(dt_module.QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path))
        with qtbot.waitSignal(tab.output_directory_saved) as blocker:
            tab._browse_directory()
        assert blocker.args == [str(tmp_path)]

    def test_settings_shows_the_new_folder(self, qtbot, config_manager, tmp_path):
        from src.ui.settings_tab import SettingsTab

        settings = SettingsTab(config_manager)
        qtbot.addWidget(settings)
        settings.show_output_directory(str(tmp_path))
        assert settings.output_input.text() == str(tmp_path)

    def test_settings_format_check_handles_value_error(self):
        from src.ui.advanced_download_options import AdvancedDownloadOptions

        assert AdvancedDownloadOptions._format_error("b[asr<1.5.5]") == "error_format_syntax"

    def test_format_reload_keeps_unsaved_proxy(self, qtbot, config_manager):
        from src.ui.advanced_download_options import AdvancedDownloadOptions

        options = AdvancedDownloadOptions()
        qtbot.addWidget(options)
        options.load(config_manager.get_config())
        options.proxy_input.setText(SECRET_PROXY)
        config_manager.update_config(video_codec_preference="vp9", filename_template_preset="date_title")
        options.load_format_options(config_manager.get_config())
        assert options.proxy_input.text() == SECRET_PROXY
        assert options.video_codec_combo.currentData() == "vp9"
        assert options.filename_combo.currentData() == "date_title"


def tr_count_text(key, count, **kwargs):
    from src.utils.translations import tr_count

    return tr_count(key, count, **kwargs)


class TestNewControls:
    def test_capture_and_apply_round_trip(self, tab):
        tab.embed_cover_checkbox.setChecked(True)
        tab.subtitle_mode_combo.setCurrentIndex(tab.subtitle_mode_combo.findData("separate"))
        preset = tab.capture_preset("P")
        assert preset.embed_thumbnail is True
        assert preset.subtitle_mode == "separate"
        tab.apply_preset(DownloadPreset(name="Default"))
        assert not tab.embed_cover_checkbox.isChecked()
        assert tab.subtitle_mode_combo.currentData() == "embed"
        tab.apply_preset(preset)
        assert tab.embed_cover_checkbox.isChecked()
        assert tab.subtitle_mode_combo.currentData() == "separate"

    def test_task_carries_the_options(self, tab):
        tab.embed_cover_checkbox.setChecked(True)
        tab.subtitle_mode_combo.setCurrentIndex(tab.subtitle_mode_combo.findData("both"))
        task = tab._build_task("https://youtube.com.example.net/watch", "/tmp/out")
        assert task.embed_thumbnail is True
        assert task.subtitle_mode == "both"

    def test_mode_combo_follows_the_subtitles_checkbox(self, tab):
        assert not tab.subtitle_mode_combo.isEnabled()
        tab.subtitles_checkbox.setChecked(True)
        assert tab.subtitle_mode_combo.isEnabled()
