"""
Photos of an X post.

yt-dlp's X extractor (``TwitterIE``) drops every media item of type
``photo``, so a post with photos only fails with "No video could be found in
this tweet", and the photos of a mixed post are lost. ``make_twitter_photo_ie``
builds a subclass with the same ``ie_key`` that adds one entry per photo. Each
entry has the photo as ``thumbnails`` and no formats, the same shape as a
photo item of an Instagram carousel, so one code path downloads both (see
``utils/photo_posts.py``).

The subclass depends on one private method of the engine, ``_extract_status``
(the status JSON of the post), and on the shape of that JSON. A fixture test
(``tests/test_photo_posts.py``) runs it on a recorded status, so an engine
update that changes the shape fails the test loudly.

The engine is imported inside the function: only ``yt_dlp_wrapper`` puts the
vendored engine on ``sys.path``, and it does that before it calls this.
"""

from __future__ import annotations

from typing import Any

_ie_class: type | None = None

# A link that follows white space, up to the next plain space.
_LINK_START = ("http://", "https://")


def strip_links(text: str) -> str:
    """Remove each ``<white space>http(s)://<non-space characters>`` run.

    This does what ``re.sub(r"\\s+(https?://[^ ]+)", "", text)`` does, in one
    pass. That pattern is slow on a long run of white space with no link
    behind it, because it retries at every position of the run. Here a failed
    run is skipped as a whole.
    """
    out: list[str] = []
    n = len(text)
    pos = 0  # start of the text not yet copied
    i = 0
    while i < n:
        if not text[i].isspace():
            i += 1
            continue
        j = i
        while j < n and text[j].isspace():
            j += 1
        end = _link_end(text, j)
        if end is not None:
            out.append(text[pos:i])
            pos = i = end
            continue
        i = j
    out.append(text[pos:])
    return "".join(out)


def _link_end(text: str, start: int) -> int | None:
    """End of the ``http(s)://<non-space characters>`` link at ``start``, or None."""
    if not text.startswith(_LINK_START, start):
        return None
    body = start + (7 if text.startswith("http://", start) else 8)
    end = text.find(" ", body)
    if end == -1:
        end = len(text)
    return end if end > body else None


def make_twitter_photo_ie() -> type:
    """Return the ``TwitterIE`` subclass that also reads photos (built once)."""
    global _ie_class
    if _ie_class is None:
        _ie_class = _build_ie_class()
    return _ie_class


def _build_ie_class() -> type:
    from yt_dlp.extractor.twitter import TwitterIE
    from yt_dlp.utils import ExtractorError, traverse_obj

    class TwitterPhotoIE(TwitterIE):
        """``TwitterIE`` that adds the photos of a post as image entries."""

        # The class name would give another key; the key must stay "Twitter"
        # so this class replaces the engine's one in the YoutubeDL instance.
        @classmethod
        def ie_key(cls) -> str:
            return TwitterIE.ie_key()

        IE_NAME = TwitterIE.IE_NAME

        _status_cache: tuple[str, dict[str, Any]] | None = None

        def _extract_status(self, twid):
            # Read the status once for this class and for the engine's code.
            if self._status_cache and self._status_cache[0] == twid:
                return self._status_cache[1]
            status = super()._extract_status(twid)
            self._status_cache = (twid, status)
            return status

        def _real_extract(self, url):
            twid, selected_index = self._match_valid_url(url).group("id", "index")
            try:
                return self._extract_with_photos(url, twid, selected_index)
            finally:
                self._status_cache = None

        # ----- extraction -----

        def _all_media(self, status):
            return traverse_obj(status, ((None, "quoted_status"), "extended_entities", "media", ..., {dict})) or []

        def _extract_with_photos(self, url, twid, selected_index):
            status = self._extract_status(twid)
            media = self._all_media(status)
            photos, others = _split_media(media)
            if not photos:
                return super()._real_extract(url)

            info = _post_info(twid, status)
            if selected_index and not self._yes_playlist(
                twid, selected_index, video_label="URL-specified media number"
            ):
                return self._extract_selected(url, twid, selected_index, media, info)

            base = self._extract_base(url) if (others or status.get("card")) else None
            entries = _entries_of(base)
            photo_entries = [_photo_entry(info, twid, m) for m in photos]
            if not entries and len(photo_entries) == 1:
                return photo_entries[0]
            return self._merge(info, base, entries, photo_entries)

        def _extract_selected(self, url, twid, selected_index, media, info):
            """The URL names one media item (``/photo/2``): return just that one."""
            desired = _selected_media(media, selected_index)
            if desired is None:
                raise ExtractorError(f"Media #{selected_index} is unavailable", expected=True)
            if desired.get("type") == "photo":
                return _photo_entry(info, twid, desired)
            return super()._real_extract(url)

        def _extract_base(self, url):
            """The engine's own result (videos, cards), or None for photos only."""
            try:
                return super()._real_extract(url)
            except ExtractorError:
                return None

        def _merge(self, info, base, entries, photo_entries):
            return self.playlist_result(_numbered_entries(info, base, entries, photo_entries), **info)

    return TwitterPhotoIE


def _split_media(media):
    """The photos of the post, and the other media items."""
    photos = [m for m in media if m.get("type") == "photo"]
    others = [m for m in media if m.get("type") != "photo"]
    return photos, others


def _selected_media(media, selected_index):
    """The media item that the URL names (``/photo/2`` is the second), or None."""
    number = int(selected_index)
    return media[number - 1] if 0 < number <= len(media) else None


def _entries_of(result):
    """The entries of the engine's result: a list, empty for no result."""
    if not result:
        return []
    if result.get("_type") == "playlist":
        return list(result.get("entries") or [])
    return [result]


def _numbered_entries(info, base, entries, photo_entries):
    """The videos, then the photos, with a number in each title."""
    if base is not None and base.get("_type") != "playlist" and entries:
        # A single video: number it, as the engine does for several.
        entries[0] = {**entries[0], "title": f"{entries[0].get('title') or info['title']} #1"}
    for number, entry in enumerate(photo_entries, len(entries) + 1):
        entry["title"] = f"{entry['title']} #{number}"
    return [*entries, *photo_entries]


def _post_info(twid, status):
    """The fields every entry of the post shares (as the engine builds them)."""
    from yt_dlp.utils import format_field, int_or_none, str_or_none, traverse_obj, truncate_string, unified_timestamp

    title = description = (
        traverse_obj(status, (("full_text", "text"), {lambda x: x.replace("\n", " ")}), get_all=False) or ""
    )
    # Drop 'https://t.co/...' links from file names, as the engine does.
    title = truncate_string(strip_links(title), left=72)
    user = status.get("user") or {}
    uploader = user.get("name")
    if uploader:
        title = f"{uploader} - {title}"
    uploader_id = user.get("screen_name")
    return {
        "id": twid,
        "title": title,
        "description": description,
        "uploader": uploader,
        "timestamp": unified_timestamp(status.get("created_at")),
        "channel_id": str_or_none(status.get("user_id_str")) or str_or_none(user.get("id_str")),
        "uploader_id": uploader_id,
        "uploader_url": format_field(uploader_id, None, "https://twitter.com/%s"),
        "view_count": int_or_none(status.get("view_count")),
        "like_count": int_or_none(status.get("favorite_count")),
        "repost_count": int_or_none(status.get("retweet_count")),
        "comment_count": int_or_none(status.get("reply_count")),
        "age_limit": 18 if status.get("possibly_sensitive") else 0,
        "tags": traverse_obj(status, ("entities", "hashtags", ..., "text")),
    }


def _photo_entry(info, twid, media):
    from yt_dlp.utils import int_or_none, str_or_none, traverse_obj, update_url_query

    media_id = traverse_obj(media, "id_str", "id", expected_type=str_or_none) or twid
    media_url = media.get("media_url_https") or media.get("media_url")
    size = media.get("original_info") or {}
    thumbnails = []
    if media_url:
        thumbnails.append(
            {
                "id": "orig",
                "url": update_url_query(media_url, {"name": "orig"}),
                "width": int_or_none(size.get("width") or size.get("w")),
                "height": int_or_none(size.get("height") or size.get("h")),
            }
        )
    return {**info, "id": media_id, "display_id": twid, "formats": [], "thumbnails": thumbnails}
