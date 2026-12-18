"""
ydl options for the cover art and subtitle mode options (build_ydl_opts).

Embedding cover art needs no mutagen for MP3, M4A, MP4 and MKV. Other types
are skipped, because the engine raises an error for them.
"""

import pytest

from src.backend.download_options import DownloadOptions, build_postprocessors, build_ydl_opts
from src.models.download_task import DownloadTask, _check_field_values, _read_persisted_fields

OUT = "/tmp/out"


def _opts(**kwargs):
    return DownloadOptions("https://youtube.com.example.net/watch", OUT, "best", **kwargs)


def _keys(options):
    return [p["key"] for p in build_postprocessors(options)]


class TestCoverArt:
    def test_off_by_default(self):
        opts = build_ydl_opts(_opts(download_thumbnail=False))
        assert "writethumbnail" not in opts
        assert "postprocessors" not in opts

    @pytest.mark.parametrize("fmt", ["mp3", "m4a"])
    def test_audio_embed_only_deletes_the_jpg(self, fmt):
        options = _opts(audio_only=True, audio_format=fmt, embed_thumbnail=True, download_thumbnail=False)
        opts = build_ydl_opts(options)
        assert opts["writethumbnail"] is True
        assert opts["postprocessors"][-1] == {"key": "EmbedThumbnail", "already_have_thumbnail": False}
        assert _keys(options) == ["FFmpegExtractAudio", "FFmpegThumbnailsConvertor", "EmbedThumbnail"]

    def test_embed_and_thumbnail_keeps_the_jpg(self):
        options = _opts(audio_only=True, audio_format="mp3", embed_thumbnail=True, download_thumbnail=True)
        assert build_postprocessors(options)[-1] == {"key": "EmbedThumbnail", "already_have_thumbnail": True}

    @pytest.mark.parametrize("container", ["mp4", "mkv"])
    def test_video_containers(self, container):
        options = _opts(video_container=container, embed_thumbnail=True, download_thumbnail=False)
        assert build_ydl_opts(options)["writethumbnail"] is True
        assert _keys(options)[-1] == "EmbedThumbnail"

    def test_embed_goes_after_metadata(self):
        options = _opts(
            audio_only=True, audio_format="mp3", embed_thumbnail=True, download_thumbnail=False, download_metadata=True
        )
        assert _keys(options)[-2:] == ["FFmpegMetadata", "EmbedThumbnail"]

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"audio_only": True, "audio_format": "opus"},
            {"audio_only": True, "audio_format": "flac"},
            {"audio_only": True, "audio_format": "wav"},
            {"audio_only": True, "audio_format": "vorbis"},
            {"video_container": "webm"},
            {"video_container": None},
        ],
    )
    def test_unsupported_types_are_skipped(self, kwargs):
        options = _opts(embed_thumbnail=True, download_thumbnail=False, **kwargs)
        opts = build_ydl_opts(options)
        assert "writethumbnail" not in opts
        assert "EmbedThumbnail" not in _keys(options)

    def test_thumbnail_alone_unchanged(self):
        options = _opts(download_thumbnail=True)
        assert build_ydl_opts(options)["writethumbnail"] is True
        assert _keys(options) == ["FFmpegThumbnailsConvertor"]


class TestSubtitleMode:
    def _subs(self, mode, **kwargs):
        return _opts(
            download_subtitles=True,
            subtitle_languages="he,en",
            subtitle_mode=mode,
            download_thumbnail=False,
            **kwargs,
        )

    def test_default_is_embed(self):
        assert _opts().subtitle_mode == "embed"

    def test_embed(self):
        opts = build_ydl_opts(self._subs("embed"))
        assert opts["writesubtitles"] is True
        assert opts["subtitleslangs"] == ["he", "en"]
        assert opts["postprocessors"] == [{"key": "FFmpegEmbedSubtitle"}]

    def test_separate(self):
        opts = build_ydl_opts(self._subs("separate"))
        assert opts["writesubtitles"] is True
        assert opts["subtitleslangs"] == ["he", "en"]
        assert opts["subtitlesformat"] == "srt"
        assert "postprocessors" not in opts

    def test_both(self):
        opts = build_ydl_opts(self._subs("both"))
        assert opts["writesubtitles"] is True
        assert opts["postprocessors"] == [{"key": "FFmpegEmbedSubtitle", "already_have_subtitle": True}]

    @pytest.mark.parametrize("mode", ["embed", "separate", "both"])
    def test_audio_only_keeps_the_files(self, mode):
        options = self._subs(mode, audio_only=True)
        opts = build_ydl_opts(options)
        assert opts["writesubtitles"] is True
        assert "FFmpegEmbedSubtitle" not in _keys(options)

    def test_no_subtitles_no_processor(self):
        assert "FFmpegEmbedSubtitle" not in _keys(_opts(subtitle_mode="both"))


class TestTaskFields:
    def _entry(self, **extra):
        return {
            "url": "https://youtube.com.example.net/watch",
            "output_directory": OUT,
            "quality": "Best Quality",
            **extra,
        }

    def test_old_queue_entry_uses_defaults(self):
        kwargs = _read_persisted_fields(self._entry())
        _check_field_values(kwargs)
        task = DownloadTask(**kwargs)
        assert task.subtitle_mode == "embed"
        assert task.embed_thumbnail is False

    def test_new_fields_load(self):
        kwargs = _read_persisted_fields(self._entry(subtitle_mode="both", embed_thumbnail=True))
        _check_field_values(kwargs)
        assert kwargs["subtitle_mode"] == "both"

    def test_unknown_mode_is_rejected(self):
        kwargs = _read_persisted_fields(self._entry(subtitle_mode="nope"))
        with pytest.raises(ValueError):
            _check_field_values(kwargs)
