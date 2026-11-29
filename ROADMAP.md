# YT-DLP Studio - Roadmap

**Part of NXTools by NX1X**
Website: https://nx1xlab.dev/nxtools

---

## Current Version: 1.0.0 (Stable)

> The project is **stable** since 1.0.0 (2026-11-28) and in maintenance mode: dependency and engine updates, security fixes and site fixes. New features come only by explicit decision.
>
> Latest released: **1.0.0** (2026-11-28): photo posts from Instagram and X, Help links from the app to the website guide, Qt 6.12 through PySide6-Essentials, faster CI, and the 0.5.0 leftovers. 1.0.0 is not code-signed (see "After 1.0"). The winget package waits for Microsoft's review.
>
> Earlier private development history (up through internal version 0.9.2) is archived in the private `docs-internal/OLD_CHANGELOG.md`. The reasoning behind the version reset to 0.1.0 lives in the private `docs-internal/VERSIONING.md`.

### Completed Features

#### Core Download Features
- ✅ User-friendly GUI for yt-dlp video downloader
- ✅ Support for YouTube and 1000+ websites
- ✅ Multiple quality options:
  - Best Quality (automatic)
  - 8K (4320p)
  - 4K (2160p)
  - 2K (1440p)
  - 1080p (Full HD)
  - 720p (HD)
  - 480p (SD)
  - 360p
- ✅ Audio-only download with quality options:
  - 320kbps
  - 256kbps
  - 192kbps
  - 128kbps

#### Format Support
- ✅ Video container formats:
  - MP4 (best compatibility)
  - MKV (Matroska)
  - WebM
  - Auto (best quality)
- ✅ Audio formats:
  - MP3 (most compatible)
  - M4A/AAC (high quality)
  - OPUS (best quality/size ratio)
  - FLAC (lossless)
  - WAV (uncompressed)
  - Vorbis/OGG

#### Advanced Features
- ✅ **Comment download** (v3.0.0)
  - Downloads video comments to separate .txt file
  - Includes comment metadata (author, likes, timestamp)
  - Formatted output with comment count
  - "Comments" appended to filename
- ✅ Subtitle download and selection
  - Auto-download subtitles in multiple languages
  - Manual subtitle selection dialog
  - Support for auto-generated and manual subtitles
- ✅ Thumbnail download
- ✅ Metadata download (.info.json)
- ✅ Download speed limiting
- ✅ Playlist support
- ✅ Queue management system (up to 3 concurrent downloads, pause and resume the queue)
- ✅ Batch download: paste many URLs, or import them from a text file
- ✅ Download history tracking
- ✅ Auto-numbering for duplicate downloads

#### User Experience
- ✅ **Audio/visual alerts** (v3.0.0)
  - Success sound on download completion
  - Error sound on download failure
- ✅ Dark/Light theme toggle
- ✅ Multi-language support (English/Hebrew with RTL layout)
- ✅ Comprehensive keyboard shortcuts
- ✅ Progress tracking with speed and ETA
- ✅ Detailed logging
- ✅ FFmpeg bundled (no external dependencies)

#### User Interface
- ✅ Download Tab (main interface)
- ✅ Queue Tab (manage download queue)
- ✅ History Tab (view past downloads)
- ✅ Settings Tab (configuration and preferences)
- ✅ **About Tab** (v3.0.0 - reorganized)
  - Details section
  - About the Developer (NX1X/NXTools)
  - Credits (opensource projects)
  - Keyboard Shortcuts

---

## Future Roadmap

### v0.2.0 - Linux (Ubuntu) Desktop Support  *(released 2026-09-20)*
First officially built and published Linux desktop package, alongside the existing Windows EXE.
- ✅ Platform-aware FFmpeg / Deno resolution (no hardcoded `.exe`)
- ✅ Linux-aware in-app updater (selects the Linux archive; reveals in file manager)
- ✅ PNG application icon + `.desktop` launcher + hicolor icons
- ✅ `install.sh` / `uninstall.sh` (per-user `~/.local` install, no root; distro-agnostic FFmpeg guidance)
- ✅ Linux build in CI (build + release), with a runtime smoke-launch and Sigstore provenance
- ✅ Wide-distro support: built on glibc 2.35 (Ubuntu 22.04+, Debian 12+, Fedora 36+, Arch, ...)
- ✅ Restored Python 3.10 support (run-from-source on stock Ubuntu 22.04)

#### Open follow-ups (carried past the release)
- ⬜ Community testing on multiple distributions before promoting to "stable Linux"
- ✅ **Website:** add the Linux download to the website, and update docs + marketing to say the app is available for **Windows and Linux** (was Windows-only). Lives in the separate `yt-dlp-studio-website` repo.
- ✅ **Website SEO / GEO pass:** update on-page keywords for cross-platform reach (e.g. "yt-dlp GUI for Windows and Linux", "Linux video downloader", "Ubuntu / Debian / Fedora yt-dlp desktop app", "open-source YouTube downloader"), refresh page titles + meta descriptions + OpenGraph/Twitter cards, add/verify JSON-LD `SoftwareApplication` structured data listing both `operatingSystem` values, keep `sitemap.xml` / `robots.txt` / `llms.txt` current so AI answer engines surface the Linux support too.

### Path to 1.0

Planned on 2026-10-30. Each release ships only when CI is green (including the
bundle check), a real download test passes, and the Windows build is smoke-tested
by hand.

| Release | Theme | Goal |
|---|---|---|
| 0.3.0 | Installable | Real installers on Windows and Linux, and updates that replace the app |
| 0.4.0 | Reliable | Fix known bugs, simplify the download path, test the UI |
| 0.5.0 | Complete | Add the missing basics: cookies, filename templates, format options |
| 0.6.0 | Photos | Photo posts, Qt 6.12, help links to the website guide, leftovers; then feature freeze |
| 1.0.0 | Stable | Beta exit, unsigned Windows builds; winget as soon as Microsoft accepts it; maintenance mode after that |

Plan updated on 2026-11-28: reach 1.0.0 soon, and without code signing. The
SignPath Foundation declined the application on 2026-11-28 (see the
"After 1.0" list). After 1.0.0 the project goes into
maintenance mode: dependency and engine updates, security fixes and site fixes.
New features come only by explicit decision.

### v0.3.0 - Installable  *(released 2026-10-31)*
Ship the app the way users on each OS expect, and keep the no-install option.
- ✅ **Windows installer** (#61): a per-user Inno Setup installer that needs no admin rights. It adds a Start-menu shortcut, an uninstaller and a stable install path. The portable EXE and ZIP stay.
- ✅ **In-place updates** (#64): the updater downloads the new installer, runs it silently and restarts the app. This removes the "two copies" limitation (see `docs/UPDATE_SERVICE_NOTES.md`).
- ✅ **Portable copy** (#64): honest updater text ("download the new version", not "run the installer").
- ✅ **Uninstall keeps user data** (#61): settings and download history stay unless the user chooses to delete them.
- ✅ **CI installer test** (#61) on a Windows runner: silent install, launch, silent uninstall, then check that user data survives.
- ✅ **Hash-pin every CI install** *(done in 0.2.1)*: the `pip install -e .[dev]` steps became `--require-hashes -r requirements/dev.txt`, clearing the 6 Scorecard `PinnedDependenciesID` alerts and Sonar S8541/S8544. Whether the SonarCloud gate itself turns green is tracked in [#33](https://github.com/NX1X/yt-dlp-studio/issues/33).
- ✅ Removed the `http://` retry adapter mount in `update_checker.py` (Sonar hotspot S5332) *(done in 0.2.1)*.
- ✅ Also in 0.3.0, from the 0.4.0 list: the queue survives a restart and failed tasks can be retried (#63), desktop notifications work (#62), the real file name is shown and opened (#65), and the History tab records downloads (#66).
- Note: release binaries stay **unsigned** until code signing is available (see "After 1.0"). Sigstore provenance already lets users verify downloads.

### v0.3.1 - Linux packages and winget  *(released 2026-10-31)*
Moved from 0.3.0 so the Windows installer could ship first.
- ✅ **Linux packages** (#69): AppImage, `.deb` (Debian, Ubuntu) and `.rpm` (Fedora). CI builds and smoke-launches each one. The `.tar.gz` with `install.sh` stays. Packaging tools are checked against the project's software-origin policy before use.
- ⬜ **winget:** submit a manifest to `microsoft/winget-pkgs` for the 0.3.0 installer. Not tied to a release: Microsoft reviews it separately.
- ✅ Also in 0.3.1 (#70): the "Enable Desktop Notifications" setting works, the tray menu is translated, plyer and 122 unused translation keys are removed.

### v0.4.0 - Reliable  *(released 2026-11-01)*
Fix what is known to be broken, and make the download path safe to change.
- ✅ **Delete dead code:** `src/ui/video_player_widget.py`, `src/ui/filter_dialog.py` and `src/ui/bandwidth_widget.py` (431 statements). Nothing imports them.
- ✅ *(moved to 0.5.0, released in 0.5.0)* **Refactor `YtDlpWrapper.download()`:** split the ~500-line method (SonarCloud S3776 cognitive complexity 136, S107 with 15 parameters) into helpers plus a `DownloadOptions` object. Pin the current behaviour with tests first, and run a live download test before merging.
- ✅ **Desktop notifications that work** on Windows and Linux. Before 0.3.0, every download logged `Could not send notification: No usable implementation found!` on Windows, and toasts fail on desktops without a tray (for example stock GNOME). Use Qt-native notifications, with `notify-send` as the Linux fallback, and a tray icon that is always available.
- ✅ **Fix the false log line:** the code logs `Notification sent` even after a failed notification. Log success only when a notification was sent.
- ✅ **Fix the audio-only label:** an audio-only download logs `Task N completed: video file`. Report the real output type.
- ✅ **Keep the queue across restarts:** save pending and unfinished tasks, and resume them on the next start. yt-dlp already continues `.part` files; the app does not yet save its queue.
- ✅ **Retry failed tasks:** a Retry button, plus one automatic retry for network errors. (yt-dlp already retries up to 10 times inside one download.)
- ✅ Also in 0.4.0: tray mode (#75), duplicate numbering (#76), no console flash and a startup Environment line (#74), Hebrew notifications and statuses (#73), the update restart fix (#78), Deno on Linux (#80).
- ⬜ *(moved to 0.4.x)* **UI tests** for the Download tab (9% covered today), Settings (9%), History (8%) and the update dialog (0%). Target: about 70% overall coverage (41% today).
- ✅ *(moved to 0.4.x, released in 0.5.0)* **Weekly extractor check in CI:** a weekly workflow reads one public YouTube video and one playlist (no download) and opens an `extractor-broken` issue if extraction fails. It covers YouTube and, since 0.6.0, TikTok (one public video, on GitHub runners only), not every tested site.

### v0.5.0 - Complete  *(released 2026-11-28)*
Add the basics users expect before 1.0.
- ✅ **Cookies from the browser** for private and age-restricted videos. Firefox only, on every system. Chrome 127 and later, and Edge (seen in the Windows 11 test), use app-bound cookie encryption that yt-dlp cannot read, so Chromium browsers are not offered.
- ✅ **Filename templates**: Title_Quality (default), Uploader - Title, Date - Title, or a custom template.
- ✅ **Format options**: video codec (H.264, H.265, VP9, AV1), audio codec (AAC, Opus, Vorbis), and a custom format string for advanced users.
- ✅ **Proxy setting**: http, https, socks5 and socks5h.
- ✅ **Site tiers**: "Tested" for the sites checked every release (YouTube, Instagram, TikTok, Facebook, X), and "Experimental" for the other 1000+ yt-dlp sites, clearly labelled as untested.
- ✅ **Versioned config and history files**, with migration of older files. v1.0 promises these formats stay compatible, so they need a version field first.

### v0.6.0 - Photos, then feature freeze  *(not released on its own: shipped in 1.0.0)*
- ✅ **Photo posts (Instagram, X):** Instagram photos and carousels through yt-dlp (the images are already in its info), and X photos through a small extractor extension. Facebook photo posts get a clear message. TikTok slideshows need new extractor code. A second engine (gallery-dl) is not used: its GPL-2.0-only license cannot be combined with this Apache-2.0 app in one EXE.
- ✅ **Qt 6.12** with the smaller `PySide6-Essentials` package.
- ✅ **F1 and Help links to the website guide:** F1 opens the guide section of the current tab. Help links are in the About tab, the Advanced Download Options and the download error dialog.
- ✅ **Faster CI.**
- ✅ **Leftovers from 0.5.0:** the Download tab remembers which sections are open, "Remove from history" for one entry, one duplicate question for batch links, and SonarCloud findings.
- ✅ **Feature freeze** for 1.0.0.

### v1.0.0 - Stable Release  *(released 2026-11-28)*
The first non-beta release. Reached when:
- ✅ Every 0.3.0 to 0.6.0 item has shipped, or was moved to "After 1.0" by decision
- ✅ No known critical UI bugs
- ✅ Feature set frozen (no breaking changes planned for short term)
- ✅ Config and history file formats stable (backwards-compatibility commitment begins here)
- ✅ Tested clean on Windows 11 by hand (a manual checklist). Windows 10 should work but is not tested. CI runs the tests on `windows-2025` (Windows Server 2025) and `windows-2022`. These are Windows Server images, not Windows 10 or 11, so CI does not replace the hand test.
- ✅ Documentation complete: [user guide](docs/USER_GUIDE.md), [troubleshooting](docs/TROUBLESHOOTING.md) and [install guide](docs/INSTALLATION_GUIDE.md) are written and the website guide (studio.nx1xlab.dev/guide.html) matches the finished UI
- ✅ The repository is public, so users can download releases and the in-app updater can find them
- ⏳ **winget:** the package `NX1X.YTDLPStudio` is in review (`microsoft/winget-pkgs` pull request #491937, opened 2026-11-28 for 1.0.0, waiting for a Microsoft moderator; it replaces #467730 for 0.3.1, which was closed). It is part of 1.0.0 as soon as Microsoft accepts it. After that, `release.yml` opens a winget update pull request for each release.
- Windows release signing is **not** part of 1.0.0. The maintainer decided on 2026-11-28 to release 1.0.0 without it, and the SignPath Foundation declined the application on the same day.
- ⬜ Optional, moved after 1.0.0: release artifacts for Linux and Windows are Sigstore-signed (cosign + keyless OIDC) so any
  user - Linux, macOS, or Windows - can cryptographically verify the
  download independent of Authenticode/SmartScreen. SLSA build provenance
  attestations are already published on every release (see
  `actions/attest-build-provenance` in
  [`.github/workflows/release.yml`](.github/workflows/release.yml));
  remaining work is a `cosign sign-blob` step that publishes the detached
  `.sig` + `.crt` next to each release asset. Implementation notes,
  key-management decisions (keyless vs. managed), and end-user verification
  instructions live in the private `docs-internal/SIGSTORE_SIGNING.md`.


After 1.0.0 the project is in **maintenance mode**: dependency and engine updates, security fixes, site fixes and the weekly extractor check. New features come only by explicit decision.

### After 1.0 (not scheduled)
Kept as ideas. None of these block 1.0.
- Windows code signing through the SignPath Foundation: reapply once the project has more public visibility (declined 2026-11-28 for that reason). See [docs/CODE_SIGNING.md](docs/CODE_SIGNING.md).
- Download scheduling (download at a set time)
- Browser extension (send a link from the browser)
- Bitrate and frame-rate control
- Custom FFmpeg post-processing commands
- Automatic file organization (by channel, date, and so on)
- Channel and playlist monitoring (download new videos automatically)
- Download notifications by email or Discord
- Export and import download presets
- Cloud storage (Google Drive, Dropbox, OneDrive)
- More Linux formats: Flatpak and AUR
- macOS build (`.app`, `.dmg`); PyInstaller is platform-native, so this needs a macOS CI runner
- Android app; a separate effort, likely with a different UI toolkit
- Plugin system, web interface, API server, full UI redesign
- **Containerized reproducible builds with [Dagger](https://dagger.io)**: move lint, tests, and the **Linux** PyInstaller build into a Dagger module (`dagger call ...`) that runs the same containerized pipeline locally and in CI. Real win: the Linux glibc floor is pinned by the container base image instead of the GitHub runner image. The Windows EXE build stays on a native `windows-2025` runner (Dagger runs Linux containers only). Blocked for now: pin to a stable Dagger release (0.21.x); the 1.0 beta line cannot yet install its Python SDK (`v1@v1` ref bug).

---

## Potential Features (Under Consideration)

### Download Features
- Video preview before download (thumbnail gallery, duration, size estimate)
- Smart quality selection (based on internet speed)
- Live stream recording (save ongoing streams)
- 360° video download support

### Organization
- Download statistics (downloads per day, total size, most-used sites)
- Custom tags and categories
- Search within download history
- Duplicate detection and management
- Automatic file renaming templates

### Performance
- Multi-connection downloads (faster speeds)
- Download acceleration
- Bandwidth management (limit by time of day)
- Smart caching (avoid re-downloading)

### Integration
- Command-line interface (CLI mode)
- REST API for automation
- Integration with media servers (Plex, Jellyfin, Emby)
- Integration with cloud services

### Accessibility
- High contrast mode
- Screen reader support
- Font size adjustment
- Custom UI scaling

---

## Not Planned / Out of Scope

The following features are **NOT** planned for YT-DLP Studio:

- ❌ Built-in video or media player (use VLC, MPC-HC, or other players)
- ❌ Video editing, including trimming, merging and watermarks (use dedicated video editors)
- ❌ Telegram integration (excluded by the project's software-origin policy)
- ❌ Torrent/P2P downloads (out of scope)
- ❌ DRM-protected content download (illegal)
- ❌ Screen recording (different use case)
- ❌ Browser automation (not needed)

---

## Contributing

We welcome contributions to YT-DLP Studio! If you have ideas for new features or improvements:

1. Check if the feature is already in this roadmap
2. Open a GitHub issue to discuss the feature
3. Submit a pull request with your changes

---

## Version History

Full per-release detail lives in [CHANGELOG.md](CHANGELOG.md) - that file is the source of truth for what shipped in each version. Current released version: **1.0.0** (2026-11-28), the first stable release, without code signing. Earlier private development history (internal 0.1.0 to 0.9.2) is archived in the private `docs-internal/OLD_CHANGELOG.md`.

---

**Last Updated:** 2026-11-28
**Current Version:** 1.0.0 (Stable)
**Status:** Active Development

For more information, visit: https://nx1xlab.dev/nxtools
