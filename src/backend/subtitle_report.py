"""Find out which requested subtitle languages a video does not have.

yt-dlp skips a missing subtitle language and only logs it at DEBUG, so the
user sees nothing. This module compares the languages the user asked for with
the ones the result lists, so the app can say it in the Activity log.

It reads only the public keys ``subtitles`` and ``automatic_captions`` of the
result. It never imports yt-dlp.
"""

from __future__ import annotations

import re
from typing import Any

# Hebrew has two codes in use. A list that asks for both is satisfied by one.
_ALIASES = {"he": "iw", "iw": "he"}


def _available_languages(info: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    for key in ("subtitles", "automatic_captions"):
        value = info.get(key)
        if isinstance(value, dict):
            found.update(str(lang) for lang, formats in value.items() if formats)
    return found


def _is_available(requested: str, available: set[str]) -> bool:
    """Match like yt-dlp: the code itself, or a pattern such as ``en.*``."""
    if requested in available:
        return True
    try:
        pattern = re.compile(requested)
    except re.error:
        return False
    return any(pattern.fullmatch(lang) for lang in available)


def missing_subtitle_languages(info: dict[str, Any] | None, requested: list[str]) -> tuple[bool, list[str]]:
    """Return ``(none_available, missing)`` for one video.

    ``none_available`` is True if the video lists no subtitle at all.
    ``missing`` holds the requested codes that it does not have, in the order
    asked. It is empty if the request is "all" or has no plain codes, and it
    leaves out one code of a Hebrew pair (he, iw) when the other is there.
    """
    if not isinstance(info, dict):
        return False, []
    available = _available_languages(info)
    if not available:
        return True, []
    wanted = [lang for lang in requested if lang and lang != "all" and not lang.startswith("-")]
    requested_set = set(wanted)
    missing: list[str] = []
    for lang in wanted:
        if _is_available(lang, available):
            continue
        alias = _ALIASES.get(lang)
        if alias in requested_set and _is_available(alias, available):
            continue
        if lang not in missing:
            missing.append(lang)
    return False, missing


def subtitle_notices(info: dict[str, Any] | None, requested: list[str]) -> list[tuple[str, list[str]]]:
    """Return the notices for a download result, as ``(kind, languages)`` pairs.

    ``kind`` is "none" (no subtitle at all) or "missing" (some languages).
    A playlist result gives one notice for each entry that needs one, with
    repeats left out.
    """
    notices: list[tuple[str, list[str]]] = []
    for entry in _videos(info):
        none_available, missing = missing_subtitle_languages(entry, requested)
        notice = ("none", []) if none_available else ("missing", missing)
        if (notice[0] == "none" or notice[1]) and notice not in notices:
            notices.append(notice)
    return notices


def _videos(info: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The single videos of a result (entries of a playlist, recursively)."""
    if not isinstance(info, dict):
        return []
    entries = info.get("entries")
    if entries:
        out: list[dict[str, Any]] = []
        for entry in entries:
            out.extend(_videos(entry))
        return out
    return [info]
