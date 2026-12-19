# YT-DLP Studio - Roadmap

**Part of [NXTools](https://nx1xlab.dev/nxtools) by NX1X.** Website: [studio.nx1xlab.dev](https://studio.nx1xlab.dev)

This page says where the app is and where it may go. What changed in each version is in [CHANGELOG.md](CHANGELOG.md).

---

## Status

- **Current version:** 1.3.0 (2026-12-19): built-in presets, text size, download statistics, a maximum frame rate, cover art and a subtitle choice. 1.0.0 (2026-11-28) was the first stable release.
- **Next version:** 1.4.0, no date yet. It adds channel and playlist monitoring, live stream recording, notifications (Discord, Slack, Telegram, email and webhooks) and a high contrast theme. After that, 1.5.0 is planned with Flatpak, AUR, cloud upload and custom FFmpeg steps.
- **Updates:** the app gets updates of the yt-dlp engine and other dependencies, security fixes and fixes for sites that stop working. New features come only by decision; see "Future ideas" below.
- **winget:** the first package `NX1X.YTDLPStudio` (version 1.0.0) passed Microsoft's automatic checks on 2026-11-28 and waits for a volunteer moderator to approve it. Newer versions go to winget after that. Until then, download from [GitHub Releases](https://github.com/NX1X/yt-dlp-studio/releases/latest).
- **Code signing:** the Windows files are not code-signed yet, so Windows SmartScreen may warn. Each release lists a SHA-256 for every file. See [docs/CODE_SIGNING.md](docs/CODE_SIGNING.md).

---

## What the app does today

- Downloads video and audio from YouTube, Instagram, TikTok, Facebook, X and the other sites that yt-dlp supports. The five named sites are tested before every release; the others are marked "Experimental".
- Single videos, playlists and channels. Photo posts from Instagram and X.
- Video from 360p up to 8K, as MP4, MKV or WebM. Audio only as MP3, M4A, OPUS, FLAC, WAV or Vorbis.
- A queue with up to 3 downloads at once. It survives a restart, you can retry failed items, and it can start at a set time.
- Download presets: save sets of download options, apply them in one click, and export or import them.
- Automatic folders by site, channel or upload month.
- Many links at once, typed in or loaded from a text file.
- Subtitles, thumbnails, metadata and comments, if you want them.
- Advanced options: cookies from Firefox for private and age-restricted videos, a proxy, file name templates, preferred codecs and a custom format string.
- A download history with search, a status filter and CSV export.
- Dark and Light themes, English and Hebrew interfaces, keyboard shortcuts, and F1 help that opens the [website guide](https://studio.nx1xlab.dev/guide.html).
- Windows: a per-user installer (no admin rights) that updates itself, a portable EXE and a ZIP. Linux: `.deb`, `.rpm`, AppImage and `.tar.gz`. FFmpeg is bundled on Windows.

---

## Released versions

| Version | Date | Theme |
|---|---|---|
| 1.3.0 | 2026-12-19 | Built-in presets, text size, statistics, frame rate, cover art, subtitle choice |
| 1.2.0 | 2026-12-18 | Presets, automatic folders, scheduled start, legal notice |
| 1.1.0 | 2026-12-18 | Maintenance: playlist crash fix, long file names, newer yt-dlp engine, subtitle notices |
| 1.0.0 | 2026-11-28 | Stable: photo posts, help links to the website guide |
| 0.5.0 | 2026-11-28 | Complete: cookies, proxy, file names, formats, new UI |
| 0.4.0 | 2026-11-01 | Reliable: bug fixes, tray mode, safer updates |
| 0.3.1 | 2026-10-31 | Linux packages: `.deb`, `.rpm` and AppImage |
| 0.3.0 | 2026-10-31 | Installable: Windows installer and in-app updates |
| 0.2.0 | 2026-09-20 | Linux desktop support |

---

## Future ideas (not scheduled)

These are ideas for future releases. None of them has a date.

- Windows code signing, free for open-source projects
- Browser extension (send a link from the browser)
- Custom FFmpeg post-processing commands
- Channel and playlist monitoring (download new videos automatically)
- Download notifications by email or Discord
- Cloud storage (Google Drive, Dropbox, OneDrive)
- More Linux formats: Flatpak and AUR
- A macOS build
- An Android app
- A plugin system, a web interface or an API
- Reproducible builds
- Live stream recording
- Integration with media servers (Plex, Jellyfin, Emby)
- More accessibility: high contrast
- More interface languages, with help from translators ([how to help](docs/TRANSLATING.md))

---

## Not planned

- A built-in video or media player. Use VLC or another player.
- Video editing (trimming, merging, watermarks). Use a video editor.
- Telegram integration.
- Torrent or other peer-to-peer downloads.
- Downloading DRM-protected content.
- Screen recording.

---

## Suggest a feature

1. Check this page and the [open issues](https://github.com/NX1X/yt-dlp-studio/issues) first.
2. Open a [feature request](https://github.com/NX1X/yt-dlp-studio/issues/new/choose) and describe what you want to do.

---

**Last updated:** 2026-12-19
