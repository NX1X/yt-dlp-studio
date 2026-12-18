"""
Tests for download presets (src/backend/download_presets.py).

A preset is checked when it comes from the config or from an import file.
Bad entries are skipped, bad options fall back to their default, and a
preset never holds browser cookies or the proxy. No test touches the real
config folder or the network.
"""

import json

import pytest

from src.backend.config_manager import ConfigManager
from src.backend.download_presets import (
    BUILTIN_PRESETS,
    FILE_FORMAT,
    FILE_VERSION,
    MAX_FILE_BYTES,
    MAX_NAME_LENGTH,
    MAX_PRESETS,
    DownloadPreset,
    PresetFileError,
    builtin_presets,
    export_data,
    load_presets,
    name_error,
    parse_presets,
    parse_presets_file_text,
    preset_from_dict,
    read_presets_file,
    unique_name,
    write_presets_file,
)

SECRET_PROXY = "http://user:secret-password@proxy.example.net:8080"


def _file_text(presets, **overrides) -> str:
    data = {"format": FILE_FORMAT, "version": FILE_VERSION, "presets": presets, **overrides}
    return json.dumps(data)


class TestPresetFromDict:
    def test_full_preset_round_trip(self, tmp_path):
        preset = DownloadPreset(
            name="Music",
            audio_only=True,
            quality="Audio 192kbps",
            audio_format="FLAC (Lossless)",
            download_subtitles=True,
            subtitle_languages="en,he",
            download_thumbnail=True,
            speed_limit=500,
            filename_template_preset="custom",
            custom_filename_template="%(title)s.%(ext)s",
            video_codec_preference="av1",
            audio_codec_preference="opus",
            output_directory=str(tmp_path / "music"),
        )
        parsed, adjusted = preset_from_dict(preset.to_dict())
        assert parsed == preset
        assert not adjusted

    def test_missing_options_use_defaults(self):
        parsed, adjusted = preset_from_dict({"name": "Plain"})
        assert parsed == DownloadPreset(name="Plain")
        assert not adjusted

    @pytest.mark.parametrize("data", [None, [], "text", 3, {"name": ""}, {"name": "   "}, {"name": 5}, {}])
    def test_unusable_entry(self, data):
        assert preset_from_dict(data) == (None, False)

    def test_name_limits(self):
        assert preset_from_dict({"name": "x" * MAX_NAME_LENGTH})[0] is not None
        assert preset_from_dict({"name": "x" * (MAX_NAME_LENGTH + 1)})[0] is None
        assert preset_from_dict({"name": "bad\x00name"})[0] is None

    def test_name_spaces_are_tidied(self):
        assert preset_from_dict({"name": "  Two   words\t"})[0].name == "Two words"

    @pytest.mark.parametrize(
        ("option", "value"),
        [
            ("quality", "9000p"),
            ("video_container", "AVI"),
            ("audio_format", "wma"),
            ("audio_only", 1),
            ("download_thumbnail", "yes"),
            ("speed_limit", -1),
            ("speed_limit", 10**9),
            ("speed_limit", True),
            ("speed_limit", 1.5),
            ("subtitle_languages", "en;rm -rf"),
            ("subtitle_languages", "x" * 500),
            ("filename_template_preset", "everything"),
            ("custom_filename_template", "../escape.%(ext)s"),
            ("video_codec_preference", "mpeg2"),
            ("audio_codec_preference", "mp3"),
            ("custom_format", "best[height<=720"),
            ("custom_format", "best\nworst"),
            ("output_directory", "/tmp/a\x00b"),
            ("output_directory", 42),
            ("output_directory", "\\\\host\\share"),
            ("output_directory", "//host/share"),
            ("output_directory", "."),
            ("output_directory", "relative/folder"),
            ("output_directory", "~"),
            ("output_directory", "~/Videos"),
            ("custom_format", "b[asr<1.5.5]"),
        ],
    )
    def test_bad_option_falls_back(self, option, value):
        parsed, adjusted = preset_from_dict({"name": "P", option: value})
        assert adjusted
        assert getattr(parsed, option) == getattr(DownloadPreset(name="P"), option)

    def test_video_quality_in_audio_mode_falls_back(self):
        parsed, adjusted = preset_from_dict({"name": "P", "audio_only": True, "quality": "720p (HD)"})
        assert adjusted
        assert parsed.quality == "Best Quality"

    def test_audio_quality_in_video_mode_falls_back(self):
        parsed, adjusted = preset_from_dict({"name": "P", "quality": "Audio 128kbps"})
        assert adjusted
        assert parsed.quality == "Best Quality"

    def test_custom_preset_without_template_falls_back(self):
        parsed, adjusted = preset_from_dict({"name": "P", "filename_template_preset": "custom"})
        assert adjusted
        assert parsed.filename_template_preset == "title_quality"

    def test_good_custom_format_is_kept(self):
        parsed, adjusted = preset_from_dict({"name": "P", "custom_format": "bestvideo[height<=720]+bestaudio/best"})
        assert not adjusted
        assert parsed.custom_format == "bestvideo[height<=720]+bestaudio/best"


class TestReviewFixes:
    def test_subtitle_language_pattern_is_kept(self):
        parsed, adjusted = preset_from_dict({"name": "P", "subtitle_languages": "en.*,-live_chat"})
        assert not adjusted
        assert parsed.subtitle_languages == "en.*,-live_chat"

    def test_absolute_folder_is_kept(self, tmp_path):
        parsed, adjusted = preset_from_dict({"name": "P", "output_directory": str(tmp_path)})
        assert not adjusted
        assert parsed.output_directory == str(tmp_path)

    def test_import_does_not_touch_the_folder(self, monkeypatch):
        def no_disk(*_args):
            raise AssertionError("the import must not look at the folder")

        monkeypatch.setattr("os.path.isdir", no_disk)
        monkeypatch.setattr("os.path.exists", no_disk)
        entry = {"name": "P", "output_directory": "//host.example.net/share"}
        result = parse_presets_file_text(_file_text([entry]))
        assert result.presets[0].output_directory == ""
        assert result.adjusted == 1

    def test_format_selector_error_catches_every_error(self):
        from src.backend.yt_dlp_wrapper import YtDlpWrapper

        assert YtDlpWrapper.format_selector_error("b[asr<1.5.5]")

    def test_format_check_error_never_escapes(self, monkeypatch):
        from src.backend.yt_dlp_wrapper import YtDlpWrapper

        def boom(_spec):
            raise RuntimeError("yt-dlp broke")

        monkeypatch.setattr(YtDlpWrapper, "format_selector_error", staticmethod(boom))
        parsed, adjusted = preset_from_dict({"name": "P", "custom_format": "best"})
        assert adjusted
        assert parsed.custom_format == ""

    def test_deep_nesting_is_rejected(self):
        # Python 3.13 raises RecursionError here, 3.14 parses it. Both end in a clear error.
        with pytest.raises(PresetFileError) as error:
            parse_presets_file_text("[" * 100000 + "]" * 100000)
        assert error.value.key in ("preset_import_not_json", "preset_import_wrong_file")

    def test_deep_nesting_inside_presets(self):
        deep = "[" * 100000 + "]" * 100000
        text = '{"format": "' + FILE_FORMAT + '", "version": 1, "presets": [' + deep + "]}"
        try:
            result = parse_presets_file_text(text)
        except PresetFileError as error:
            assert error.key == "preset_import_not_json"
        else:
            assert result.presets == []
            assert result.skipped == 1

    def test_load_presets_does_not_parse_formats(self, monkeypatch, tmp_path):
        from src.backend.yt_dlp_wrapper import YtDlpWrapper

        manager = ConfigManager(config_path=tmp_path / "config.json")
        manager.load_config()
        manager.update_config(download_presets=[DownloadPreset(name="P", custom_format="bestaudio").to_dict()])

        def no_parse(_spec):
            raise AssertionError("no yt-dlp parse on a read")

        monkeypatch.setattr(YtDlpWrapper, "format_selector_error", staticmethod(no_parse))
        assert load_presets(manager.get_config())[0].custom_format == "bestaudio"


class TestSecrets:
    def test_preset_has_no_secret_fields(self):
        keys = set(DownloadPreset(name="P").to_dict())
        assert not {k for k in keys if "proxy" in k or "cookie" in k}

    def test_secret_keys_in_a_file_are_ignored(self):
        entry = {
            "name": "P",
            "proxy_url": SECRET_PROXY,
            "proxy": SECRET_PROXY,
            "cookies_browser": "firefox",
            "cookies_profile": "secret-profile",
            "__class__": "os.system",
        }
        result = parse_presets_file_text(_file_text([entry]))
        assert result.presets == [DownloadPreset(name="P")]
        assert "secret" not in json.dumps(result.presets[0].to_dict())

    def test_export_never_holds_proxy_or_cookies(self, tmp_path):
        manager = ConfigManager(config_path=tmp_path / "config.json")
        manager.load_config()
        manager.update_config(
            proxy_url=SECRET_PROXY,
            cookies_browser="firefox",
            cookies_profile="secret-profile",
            download_presets=[DownloadPreset(name="P").to_dict()],
        )
        out = tmp_path / "presets.json"
        write_presets_file(out, load_presets(manager.get_config()))
        text = out.read_text(encoding="utf-8")
        assert "secret" not in text
        assert "proxy" not in text
        assert "cookie" not in text


class TestNames:
    def test_unique_name(self):
        assert unique_name("Music", []) == "Music"
        assert unique_name("Music", ["music"]) == "Music (2)"
        assert unique_name("Music", ["Music", "Music (2)"]) == "Music (3)"

    def test_unique_name_stays_within_limit(self):
        long_name = "x" * MAX_NAME_LENGTH
        new = unique_name(long_name, [long_name])
        assert len(new) <= MAX_NAME_LENGTH
        assert new.endswith(" (2)")

    def test_name_error(self):
        assert name_error("") == "preset_error_name_empty"
        assert name_error("x" * (MAX_NAME_LENGTH + 1)) == "preset_error_name_too_long"
        assert name_error("a\x07b") == "preset_error_name_invalid"
        assert name_error("Music", ["MUSIC"]) == "preset_error_name_taken"
        assert name_error("Music", ["Video"]) is None


class TestParseList:
    def test_not_a_list(self):
        assert parse_presets({"name": "P"}).presets == []

    def test_skips_and_renames(self):
        result = parse_presets([{"name": "A"}, "junk", {"name": "a"}, {"name": "B", "quality": "nope"}])
        assert [p.name for p in result.presets] == ["A", "a (2)", "B"]
        assert result.skipped == 1
        assert result.renamed == 1
        assert result.adjusted == 1

    def test_clash_with_taken_names(self):
        result = parse_presets([{"name": "Music"}], taken=["Music"])
        assert result.presets[0].name == "Music (2)"
        assert result.renamed == 1

    def test_limit(self):
        result = parse_presets([{"name": f"P{i}"} for i in range(5)], limit=3)
        assert len(result.presets) == 3
        assert result.skipped == 2


class TestImportFile:
    @pytest.mark.parametrize(
        ("text", "key"),
        [
            ("not json at all", "preset_import_not_json"),
            ("{", "preset_import_not_json"),
            ('{"format": NaN}', "preset_import_not_json"),
            ("[]", "preset_import_wrong_file"),
            ('{"presets": []}', "preset_import_wrong_file"),
            (_file_text([], format="other-app"), "preset_import_wrong_file"),
            (_file_text("nope"), "preset_import_wrong_file"),
            (_file_text([], version="1"), "preset_import_wrong_file"),
            (_file_text([], version=0), "preset_import_wrong_file"),
            (_file_text([], version=True), "preset_import_wrong_file"),
            (_file_text([], version=FILE_VERSION + 1), "preset_import_newer_version"),
            (_file_text([{"name": f"P{i}"} for i in range(MAX_PRESETS + 1)]), "preset_import_too_many"),
        ],
    )
    def test_rejected(self, text, key):
        with pytest.raises(PresetFileError) as error:
            parse_presets_file_text(text)
        assert error.value.key == key

    def test_too_large(self):
        text = _file_text([{"name": "P", "pad": "x" * MAX_FILE_BYTES}])
        with pytest.raises(PresetFileError) as error:
            parse_presets_file_text(text)
        assert error.value.key == "preset_import_too_large"

    def test_room_limits_import(self):
        result = parse_presets_file_text(_file_text([{"name": "A"}, {"name": "B"}]), room=1)
        assert [p.name for p in result.presets] == ["A"]
        assert result.skipped == 1

    def test_read_file_round_trip(self, tmp_path):
        presets = [DownloadPreset(name="Music", audio_only=True), DownloadPreset(name="Clips", speed_limit=100)]
        path = tmp_path / "presets.json"
        write_presets_file(path, presets)
        assert json.loads(path.read_text(encoding="utf-8")) == export_data(presets)
        assert read_presets_file(path).presets == presets

    def test_read_file_with_bom(self, tmp_path):
        path = tmp_path / "presets.json"
        path.write_bytes(b"\xef\xbb\xbf" + _file_text([{"name": "P"}]).encode("utf-8"))
        assert [p.name for p in read_presets_file(path).presets] == ["P"]

    def test_read_missing_file(self, tmp_path):
        with pytest.raises(PresetFileError) as error:
            read_presets_file(tmp_path / "missing.json")
        assert error.value.key == "preset_import_read_error"

    def test_read_binary_file(self, tmp_path):
        path = tmp_path / "presets.json"
        path.write_bytes(b"\xff\xfe\x00garbage")
        with pytest.raises(PresetFileError) as error:
            read_presets_file(path)
        assert error.value.key == "preset_import_not_json"

    def test_read_large_file(self, tmp_path):
        path = tmp_path / "presets.json"
        path.write_bytes(b" " * (MAX_FILE_BYTES + 1))
        with pytest.raises(PresetFileError) as error:
            read_presets_file(path)
        assert error.value.key == "preset_import_too_large"


class TestConfig:
    def test_old_config_without_presets_loads(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"version": 1, "output_directory": str(tmp_path)}), encoding="utf-8")
        config = ConfigManager(config_path=path).load_config()
        assert config.output_directory == str(tmp_path)
        assert config.download_presets == []

    def test_bad_presets_in_config_are_dropped(self, tmp_path):
        path = tmp_path / "config.json"
        data = {
            "version": 1,
            "output_directory": str(tmp_path),
            "download_presets": [{"name": "Good"}, "junk", {"name": ""}, {"name": "Fixed", "quality": "nope"}],
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        config = ConfigManager(config_path=path).load_config()
        assert [p["name"] for p in config.download_presets] == ["Good", "Fixed"]
        assert config.download_presets[1]["quality"] == "Best Quality"

    def test_presets_not_a_list_in_config(self, tmp_path):
        path = tmp_path / "config.json"
        data = {"version": 1, "output_directory": str(tmp_path), "download_presets": {"name": "x"}}
        path.write_text(json.dumps(data), encoding="utf-8")
        config = ConfigManager(config_path=path).load_config()
        assert config.output_directory == str(tmp_path)
        assert config.download_presets == []

    def test_bad_format_in_config_does_not_stop_loading(self, tmp_path):
        path = tmp_path / "config.json"
        data = {
            "version": 1,
            "output_directory": str(tmp_path),
            "download_presets": [{"name": "P", "custom_format": "b[asr<1.5.5]"}],
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        config = ConfigManager(config_path=path).load_config()
        assert config.output_directory == str(tmp_path)
        assert config.download_presets[0]["custom_format"] == ""

    def test_preset_check_error_does_not_stop_loading(self, tmp_path, monkeypatch):
        import src.backend.config_manager as cm_module

        def boom(*_args, **_kwargs):
            raise RuntimeError("check failed")

        monkeypatch.setattr(cm_module, "parse_presets", boom)
        path = tmp_path / "config.json"
        data = {"version": 1, "output_directory": str(tmp_path), "download_presets": [{"name": "P"}]}
        path.write_text(json.dumps(data), encoding="utf-8")
        config = ConfigManager(config_path=path).load_config()
        assert config.output_directory == str(tmp_path)
        assert config.download_presets == []

    def test_presets_survive_save_and_load(self, tmp_path):
        path = tmp_path / "config.json"
        manager = ConfigManager(config_path=path)
        manager.load_config()
        preset = DownloadPreset(name="Music", audio_only=True, quality="Audio 320kbps")
        manager.update_config(download_presets=[preset.to_dict()])
        assert load_presets(ConfigManager(config_path=path).load_config()) == [preset]


class TestBuiltinPresets:
    def test_ids_and_name_keys_are_unique(self):
        assert len({b.id for b in BUILTIN_PRESETS}) == len(BUILTIN_PRESETS) == 4
        assert len({b.name_key for b in BUILTIN_PRESETS}) == 4

    @pytest.mark.parametrize("builtin", BUILTIN_PRESETS, ids=lambda b: b.id)
    def test_passes_the_same_validation(self, builtin):
        preset = builtin.to_preset("X")
        parsed, adjusted = preset_from_dict(preset.to_dict())
        assert parsed == preset
        assert not adjusted
        assert preset.output_directory == ""
        assert preset.download_metadata is False and preset.download_comments is False

    def test_names_are_translated_in_both_languages(self):
        from src.utils.translations import get_translation_manager, tr

        try:
            for lang in ("en", "he"):
                get_translation_manager().set_language(lang)
                names = [p.name for p in builtin_presets(tr)]
                assert len(set(names)) == 4
                assert all(name and not name.startswith("preset_builtin_") for name in names)
        finally:
            get_translation_manager().set_language("en")


def _ydl_opts_for(builtin_id):
    from src.backend.download_options import DownloadOptions, build_ydl_opts
    from src.backend.format_handler import FormatHandler
    from src.utils.constants import AUDIO_FORMATS, VIDEO_CONTAINER_FORMATS

    preset = next(b for b in BUILTIN_PRESETS if b.id == builtin_id).to_preset("X")
    options = DownloadOptions(
        "https://youtube.com.example.net/watch",
        "/tmp/out",
        FormatHandler.get_format_string(preset.quality),
        audio_only=preset.audio_only,
        audio_quality=FormatHandler.get_audio_quality(preset.quality) if preset.audio_only else "192",
        audio_format=AUDIO_FORMATS[preset.audio_format],
        video_container=VIDEO_CONTAINER_FORMATS[preset.video_container],
        download_thumbnail=preset.download_thumbnail,
        embed_thumbnail=preset.embed_thumbnail,
        subtitle_mode=preset.subtitle_mode,
        download_subtitles=preset.download_subtitles,
        subtitle_languages=preset.subtitle_languages,
        video_codec=preset.video_codec_preference,
        audio_codec=preset.audio_codec_preference,
        custom_format=preset.custom_format,
    )
    return build_ydl_opts(options)


class TestBuiltinYdlOptions:
    def test_music(self):
        opts = _ydl_opts_for("music")
        assert opts["format"] == "bestaudio"
        assert opts["writethumbnail"] is True
        assert opts["postprocessors"][-1] == {"key": "EmbedThumbnail", "already_have_thumbnail": False}
        assert "writesubtitles" not in opts
        extract = next(p for p in opts["postprocessors"] if p["key"] == "FFmpegExtractAudio")
        assert extract["preferredcodec"] == "mp3"
        assert extract["preferredquality"] == "320"

    def test_video(self):
        opts = _ydl_opts_for("video")
        assert "height<=?1080" in opts["format"]
        assert opts["merge_output_format"] == "mp4"
        assert opts["format_sort"] == ["vcodec:h264", "acodec:aac"]
        assert "writesubtitles" not in opts

    def test_small(self):
        opts = _ydl_opts_for("small")
        assert "height<=?480" in opts["format"]
        assert opts["merge_output_format"] == "mp4"
        assert "format_sort" not in opts

    def test_subtitles(self):
        opts = _ydl_opts_for("subtitles")
        assert opts["format"] == "bestvideo+bestaudio/best"
        assert opts["subtitleslangs"] == ["he", "en"]
        assert opts["writesubtitles"] is True
        assert "merge_output_format" not in opts
        assert {"key": "FFmpegEmbedSubtitle", "already_have_subtitle": True} in opts["postprocessors"]


class TestNewPresetFields:
    def test_old_preset_loads_with_defaults(self):
        parsed, adjusted = preset_from_dict({"name": "Old", "download_subtitles": True})
        assert parsed.subtitle_mode == "embed"
        assert parsed.embed_thumbnail is False
        assert not adjusted

    def test_bad_values_fall_back(self):
        parsed, adjusted = preset_from_dict({"name": "P", "subtitle_mode": "everywhere", "embed_thumbnail": "yes"})
        assert parsed.subtitle_mode == "embed"
        assert parsed.embed_thumbnail is False
        assert adjusted

    @pytest.mark.parametrize("mode", ["embed", "separate", "both"])
    def test_good_modes_round_trip(self, mode):
        preset = DownloadPreset(name="P", subtitle_mode=mode, embed_thumbnail=True)
        assert preset_from_dict(preset.to_dict()) == (preset, False)
