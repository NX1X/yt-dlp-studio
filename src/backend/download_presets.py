"""
Download presets for YT-DLP Studio.

A download preset (``DownloadPreset``) is a named set of Download tab
choices: what to get (video or audio), quality, format, subtitles, extra
files, speed limit, the file name and format options from the Settings tab,
and, if the user asks for it, the download folder. "Presets" in the UI.
Not to be confused with the file name presets (``filename_template_preset``).

The presets live in the app config (``AppConfig.download_presets``) as a
list of plain dicts. They can be exported to a JSON file and imported from
one. Every value read from the config or from a file is checked here:

- A preset that is not an object or has no usable name is skipped.
- An option with a wrong type or an unknown value falls back to its default.
  The option name goes into ``adjusted``, so the UI can say so.
- Keys that are not preset options are ignored. Nothing in a file is run.

A preset never holds secrets: there is no field for browser cookies or the
proxy, so neither can reach an exported file. On import such keys are
ignored like any other unknown key.

Built-in presets (``BUILTIN_PRESETS``) ship with the app. They live in code,
not in the config, so their names follow the UI language and an app update
can improve them. They are never stored, exported or renamed. See
``builtin_presets``.

This module does no file I/O except ``read_presets_file`` and
``write_presets_file``, and no Qt.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from ..utils.constants import (
    AUDIO_FORMATS,
    AUDIO_QUALITY_MAP,
    DEFAULT_AUDIO_FORMAT,
    DEFAULT_VIDEO_CONTAINER,
    QUALITY_OPTIONS,
    VIDEO_CONTAINER_FORMATS,
)
from ..utils.logger import get_logger
from .download_options import (
    AUDIO_CODEC_SORT,
    CODEC_ANY,
    FILENAME_PRESET_CUSTOM,
    FILENAME_PRESET_TITLE_QUALITY,
    FILENAME_PRESETS,
    MAX_FPS_ANY,
    MAX_FPS_CHOICES,
    SUBTITLE_MODE_EMBED,
    SUBTITLE_MODES,
    VIDEO_CODEC_SORT,
)
from .download_preferences import validate_custom_format, validate_filename_template

logger = get_logger()

# Limits for the stored list and for an imported file.
MAX_PRESETS = 100
MAX_NAME_LENGTH = 80
MAX_FILE_BYTES = 1024 * 1024
_MAX_SUBTITLE_LANGS_LENGTH = 200
_MAX_FOLDER_LENGTH = 1024
# Same range as the speed limit field on the Download tab (KB/s).
MAX_SPEED_LIMIT = 100000

# The export file. "version" lets a later app change the shape.
FILE_FORMAT = "yt-dlp-studio-download-presets"
FILE_VERSION = 1
DEFAULT_EXPORT_NAME = "yt-dlp-studio-presets.json"

BEST_QUALITY = "Best Quality"
# Audio qualities are the keys of AUDIO_QUALITY_MAP. Video qualities are the
# other QUALITY_OPTIONS keys, plus "Best Quality" (shared by both modes).
AUDIO_QUALITIES = tuple(AUDIO_QUALITY_MAP)
VIDEO_QUALITIES = tuple(key for key in QUALITY_OPTIONS if key == BEST_QUALITY or key not in AUDIO_QUALITY_MAP)

# Letters, digits and the characters of yt-dlp subtitle language patterns,
# for example "en.*", "-live_chat" or "en,he".
_SUBTITLE_LANG_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_,.* ")


@dataclass(frozen=True)
class DownloadPreset:
    """One named set of download choices. Every value is checked."""

    name: str
    audio_only: bool = False
    quality: str = BEST_QUALITY
    video_container: str = DEFAULT_VIDEO_CONTAINER
    audio_format: str = DEFAULT_AUDIO_FORMAT
    download_subtitles: bool = False
    subtitle_languages: str = "en"
    download_thumbnail: bool = False
    # Put the thumbnail into the file as cover art (MP3, M4A, MP4, MKV)
    embed_thumbnail: bool = False
    # What to do with subtitles: "embed", "separate" or "both"
    subtitle_mode: str = SUBTITLE_MODE_EMBED
    download_metadata: bool = False
    download_comments: bool = False
    speed_limit: int = 0
    # Highest video frame rate (1.3.0): 0 (any), 60 or 30. A file from an
    # older version has no such key and loads with 0.
    max_fps: int = MAX_FPS_ANY
    # The file name and format options of the Settings tab
    filename_template_preset: str = FILENAME_PRESET_TITLE_QUALITY
    custom_filename_template: str = ""
    video_codec_preference: str = CODEC_ANY
    audio_codec_preference: str = CODEC_ANY
    custom_format: str = ""
    # "" means the preset does not change the folder.
    output_directory: str = ""

    def to_dict(self) -> dict[str, Any]:
        """The preset as a plain dict, for the config and the export file."""
        return asdict(self)

    def with_name(self, name: str) -> DownloadPreset:
        """A copy with another name."""
        return DownloadPreset(**{**self.to_dict(), "name": name})


OPTION_NAMES = tuple(f.name for f in fields(DownloadPreset) if f.name != "name")


@dataclass
class ParseResult:
    """What ``parse_presets`` made of a list.

    Attributes:
        presets: The usable presets, names unique.
        skipped: Number of entries left out (not an object, no usable name,
            or over ``MAX_PRESETS``).
        adjusted: Number of presets with at least one option replaced by
            its default.
        renamed: Number of presets that got " (2)" and so on, because the
            name was taken.
    """

    presets: list[DownloadPreset] = field(default_factory=list)
    skipped: int = 0
    adjusted: int = 0
    renamed: int = 0


class PresetFileError(Exception):
    """An import file that cannot be used. ``key`` is the translation key."""

    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


# ---------- names ----------


def clean_name(name: Any) -> str | None:
    """The name with spaces trimmed, or None if it cannot be a preset name."""
    if not isinstance(name, str):
        return None
    name = " ".join(name.split())  # also turns tabs and new lines into spaces
    if not name or len(name) > MAX_NAME_LENGTH:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        return None
    return name


def name_error(name: str, taken: Iterable[str] = ()) -> str | None:
    """Translation key of the problem with a name the user typed, or None."""
    if not name.strip():
        return "preset_error_name_empty"
    if len(name.strip()) > MAX_NAME_LENGTH:
        return "preset_error_name_too_long"
    if clean_name(name) is None:
        return "preset_error_name_invalid"
    if find_name(clean_name(name), taken) is not None:
        return "preset_error_name_taken"
    return None


def find_name(name: str, names: Iterable[str]) -> str | None:
    """The entry of ``names`` that equals ``name``, ignoring case, or None."""
    wanted = name.casefold()
    return next((existing for existing in names if existing.casefold() == wanted), None)


def unique_name(name: str, taken: Iterable[str]) -> str:
    """``name``, or ``name (2)``, ``name (3)`` and so on if it is taken."""
    taken_folded = {existing.casefold() for existing in taken}
    if name.casefold() not in taken_folded:
        return name
    number = 2
    while True:
        suffix = f" ({number})"
        candidate = name[: MAX_NAME_LENGTH - len(suffix)].rstrip() + suffix
        if candidate.casefold() not in taken_folded:
            return candidate
        number += 1


# ---------- one preset ----------


def preset_from_dict(data: Any) -> tuple[DownloadPreset | None, bool]:
    """Check one preset from the config or a file.

    Returns:
        ``(preset, adjusted)``. ``preset`` is None if ``data`` is not an
        object or has no usable name. ``adjusted`` is True if an option was
        replaced by its default.
    """
    if not isinstance(data, dict):
        return None, False
    name = clean_name(data.get("name"))
    if name is None:
        return None, False
    values, bad = _checked_values(data)
    preset = _fix_linked_options(DownloadPreset(name=name, **values), bad)
    if bad:
        # Names of the options only, never the values.
        logger.info(f"Preset options replaced by defaults: {', '.join(sorted(bad))}")
    return preset, bool(bad)


def _checked_values(data: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The valid options of ``data``, and the names of the invalid ones."""
    values: dict[str, Any] = {}
    bad: list[str] = []
    for option in OPTION_NAMES:
        if option not in data:
            continue
        value = data[option]
        if _option_ok(option, value, data):
            values[option] = value.strip() if isinstance(value, str) else value
        else:
            bad.append(option)
    return values, bad


def _fix_linked_options(preset: DownloadPreset, bad: list[str]) -> DownloadPreset:
    """Check the options that depend on other options. Adds fixed names to ``bad``."""
    defaults = DownloadPreset(name=preset.name)
    # The quality list depends on the mode, so check it once more.
    if preset.quality not in (AUDIO_QUALITIES if preset.audio_only else VIDEO_QUALITIES):
        preset = DownloadPreset(**{**preset.to_dict(), "quality": defaults.quality})
        if "quality" not in bad:
            bad.append("quality")
    # The custom file name preset needs a template.
    if preset.filename_template_preset == FILENAME_PRESET_CUSTOM and not preset.custom_filename_template:
        preset = DownloadPreset(**{**preset.to_dict(), "filename_template_preset": defaults.filename_template_preset})
        bad.append("filename_template_preset")
    return preset


def _option_ok(option: str, value: Any, data: dict[str, Any]) -> bool:
    if option in (
        "audio_only",
        "download_subtitles",
        "download_thumbnail",
        "embed_thumbnail",
        "download_metadata",
        "download_comments",
    ):
        return isinstance(value, bool)
    if option == "max_fps":
        return isinstance(value, int) and not isinstance(value, bool) and value in MAX_FPS_CHOICES
    if option == "speed_limit":
        return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_SPEED_LIMIT
    if not isinstance(value, str):
        return False
    value = value.strip()
    checks = {
        "quality": lambda: value in QUALITY_OPTIONS,
        "video_container": lambda: value in VIDEO_CONTAINER_FORMATS,
        "audio_format": lambda: value in AUDIO_FORMATS,
        "subtitle_languages": lambda: _subtitle_languages_ok(value),
        "subtitle_mode": lambda: value in SUBTITLE_MODES,
        "filename_template_preset": lambda: value in FILENAME_PRESETS,
        "custom_filename_template": lambda: _custom_template_ok(value, data),
        "video_codec_preference": lambda: value in VIDEO_CODEC_SORT,
        "audio_codec_preference": lambda: value in AUDIO_CODEC_SORT,
        "custom_format": lambda: _custom_format_ok(value),
        "output_directory": lambda: _folder_ok(value),
    }
    return checks[option]()


def _subtitle_languages_ok(value: str) -> bool:
    return len(value) <= _MAX_SUBTITLE_LANGS_LENGTH and all(ch in _SUBTITLE_LANG_CHARS for ch in value)


def _custom_template_ok(value: str, data: dict[str, Any]) -> bool:
    if not value:
        return data.get("filename_template_preset") != FILENAME_PRESET_CUSTOM
    return validate_filename_template(value) is None


def _custom_format_ok(value: str) -> bool:
    if validate_custom_format(value) is not None:
        return False
    if not value:
        return True
    # Let yt-dlp parse it, too (no network), like the Settings tab does.
    # Any error means a bad string; it must never stop an import or a load.
    from .yt_dlp_wrapper import YtDlpWrapper

    try:
        return YtDlpWrapper.format_selector_error(value) is None
    except Exception:
        return False


def _folder_ok(value: str) -> bool:
    """Empty, or an absolute local path. No network share, no "~", no relative path.

    Only the text is checked here. The folder is not touched until the user
    applies the preset.
    """
    if not value:
        return True
    if len(value) > _MAX_FOLDER_LENGTH or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return False
    # UNC and network paths (\\host\share, //host/share) and device paths (\\?\).
    if value[:2] in ("\\\\", "//", "\\/", "/\\"):
        return False
    if value.startswith("~"):
        return False
    return os.path.isabs(value)


# ---------- built-in presets ----------


@dataclass(frozen=True)
class BuiltinPreset:
    """A preset that ships with the app.

    Attributes:
        id: Stable id (never shown, never stored).
        name_key: Translation key of the name.
        options: Preset options, the same names as ``DownloadPreset`` has,
            without ``name`` and without ``output_directory``.
    """

    id: str
    name_key: str
    options: dict[str, Any]

    def to_preset(self, name: str) -> DownloadPreset:
        """The preset, with ``name`` (the translated name)."""
        return DownloadPreset(name=name, **self.options)


BUILTIN_PRESETS: tuple[BuiltinPreset, ...] = (
    BuiltinPreset(
        "music",
        "preset_builtin_music",
        {
            "audio_only": True,
            "quality": "Audio 320kbps",
            "audio_format": DEFAULT_AUDIO_FORMAT,  # MP3
            "embed_thumbnail": True,
        },
    ),
    BuiltinPreset(
        "video",
        "preset_builtin_video",
        {
            "quality": "1080p (Full HD)",
            "video_container": DEFAULT_VIDEO_CONTAINER,  # MP4
            "video_codec_preference": "h264",
            "audio_codec_preference": "aac",
        },
    ),
    BuiltinPreset(
        "small",
        "preset_builtin_small",
        {"quality": "480p (SD)", "video_container": DEFAULT_VIDEO_CONTAINER},
    ),
    BuiltinPreset(
        "subtitles",
        "preset_builtin_subtitles",
        {
            "quality": BEST_QUALITY,
            "video_container": "Auto (Best Quality)",
            "download_subtitles": True,
            "subtitle_languages": "he,en",
            "subtitle_mode": "both",
        },
    ),
)


def builtin_presets(translate: Any) -> list[DownloadPreset]:
    """The built-in presets, named with ``translate(name_key)``."""
    return [item.to_preset(translate(item.name_key)) for item in BUILTIN_PRESETS]


# ---------- lists ----------


def parse_presets(items: Any, taken: Sequence[str] = (), limit: int = MAX_PRESETS) -> ParseResult:
    """Check a list of presets (from the config or a file).

    Args:
        items: The list. Anything else gives an empty result.
        taken: Names that exist already. A preset with such a name (or a
            name used earlier in ``items``) gets " (2)" and so on.
        limit: The most presets to return. The rest count as skipped.
    """
    result = ParseResult()
    if not isinstance(items, list):
        return result
    names = list(taken)
    for item in items:
        preset, adjusted = preset_from_dict(item)
        if preset is None or len(result.presets) >= limit:
            result.skipped += 1
            continue
        name = unique_name(preset.name, names)
        if name != preset.name:
            preset = preset.with_name(name)
            result.renamed += 1
        names.append(name)
        result.presets.append(preset)
        result.adjusted += int(adjusted)
    return result


def presets_to_config(presets: Iterable[DownloadPreset]) -> list[dict[str, Any]]:
    """The value for ``AppConfig.download_presets``."""
    return [preset.to_dict() for preset in presets]


_FIELD_NAMES = frozenset(f.name for f in fields(DownloadPreset))


def load_presets(config: Any) -> list[DownloadPreset]:
    """The presets of an ``AppConfig``.

    ``ConfigManager`` checks the list once when it loads the file, and the
    app only stores checked presets, so this read does not check the values
    again (no yt-dlp parse on each read). Entries that are not objects or
    have no name are still left out.
    """
    presets = []
    for item in getattr(config, "download_presets", None) or []:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
            continue
        try:
            presets.append(DownloadPreset(**{key: value for key, value in item.items() if key in _FIELD_NAMES}))
        except TypeError:
            continue
    return presets


# ---------- export and import files ----------


def export_data(presets: Iterable[DownloadPreset]) -> dict[str, Any]:
    """The content of an export file."""
    return {"format": FILE_FORMAT, "version": FILE_VERSION, "presets": presets_to_config(presets)}


def write_presets_file(path: str | os.PathLike, presets: Iterable[DownloadPreset]) -> None:
    """Write ``presets`` to ``path`` as JSON. Raises OSError on a write error."""
    text = json.dumps(export_data(presets), ensure_ascii=False, indent=2)
    Path(path).write_text(text + "\n", encoding="utf-8")


def parse_presets_file_text(text: str, taken: Sequence[str] = (), room: int = MAX_PRESETS) -> ParseResult:
    """Check the text of an import file.

    Args:
        text: The file content.
        taken: Names of the presets the user has.
        room: How many presets can still be added.

    Raises:
        PresetFileError: The text is not JSON or not a presets file.
    """
    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        raise PresetFileError("preset_import_too_large")
    try:
        data = json.loads(text, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as error:
        logger.info(f"Preset file is not valid JSON: {type(error).__name__}")
        raise PresetFileError("preset_import_not_json") from None
    if not isinstance(data, dict) or data.get("format") != FILE_FORMAT or not isinstance(data.get("presets"), list):
        raise PresetFileError("preset_import_wrong_file")
    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise PresetFileError("preset_import_wrong_file")
    if version > FILE_VERSION:
        raise PresetFileError("preset_import_newer_version")
    if len(data["presets"]) > MAX_PRESETS:
        raise PresetFileError("preset_import_too_many")
    return parse_presets(data["presets"], taken=taken, limit=max(room, 0))


def read_presets_file(path: str | os.PathLike, taken: Sequence[str] = (), room: int = MAX_PRESETS) -> ParseResult:
    """Read and check an import file. See ``parse_presets_file_text``.

    Raises:
        PresetFileError: The file cannot be read or is not a presets file.
    """
    try:
        file_path = Path(path)
        if file_path.stat().st_size > MAX_FILE_BYTES:
            raise PresetFileError("preset_import_too_large")
        with file_path.open("rb") as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
    except OSError as error:
        logger.info(f"Cannot read preset file: {type(error).__name__}")
        raise PresetFileError("preset_import_read_error") from None
    if len(raw) > MAX_FILE_BYTES:
        raise PresetFileError("preset_import_too_large")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise PresetFileError("preset_import_not_json") from None
    return parse_presets_file_text(text, taken=taken, room=room)


def _reject_constant(name: str) -> Any:
    # NaN and Infinity are not JSON.
    raise ValueError(f"not JSON: {name}")
