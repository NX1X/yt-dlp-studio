# YT-DLP Studio v1.3.0 - Release Notes

**Release Date:** 2026-12-19
**Status:** Stable

> This file describes the **current release**. For full per-version history, see [CHANGELOG.md](CHANGELOG.md). For planned future work, see [ROADMAP.md](ROADMAP.md).
>
> The project was developed privately before the first public release. That history is archived in a private repository.

---

## What is YT-DLP Studio?

A user-friendly desktop GUI for [yt-dlp](https://github.com/yt-dlp/yt-dlp) - download video and audio from YouTube, Instagram, TikTok, Facebook, X and many more sites without touching the command line.

Version 1.0.0 was the **first stable release**. 1.1.0 was a maintenance release, 1.2.0 added presets, automatic folders and a scheduled start, and 1.3.0 adds built-in presets, text size and download statistics. The settings, history and queue file formats stay compatible. Updates of the yt-dlp engine and dependencies, security fixes and fixes for sites continue. New features come only by decision.

---

## What's new in v1.3.0

**More control, easier to read.**

- **Built-in presets.** The Preset list starts with four ready-made presets: Music (MP3 320 kbps with cover art), Video (1080p MP4), Small file (480p MP4) and Video with subtitles. Names follow the app language. Save a copy to change one.
- **Cover art.** A new "Cover art" option puts the thumbnail into MP3 and M4A audio and MP4 or MKV video. Other file types skip it, and the download still works.
- **Where subtitles go.** Choose "Embed in the video" (as before), "Separate SRT files", or both.
- **Maximum frame rate.** Any, 60 or 30 fps. If no format fits, the best one is used.
- **Text size.** 100%, 115%, 130% or 150% in Settings, applied at once.
- **Download statistics.** A Statistics button on the History tab shows counts and sizes per site and per month.
- **Hebrew:** the last English-only error texts are translated.
- **Fixes:** links with long domain endings (such as `.photography`) are accepted. Running developer scripts no longer writes to the app's log.

Not in this release: the Windows EXE is not code-signed, so SmartScreen may warn ("More info", then "Run anyway"). Every release lists a SHA-256 for each file. The winget package waits for Microsoft's review; 1.3.0 is not sent to winget before that.

Tested on Windows 11. Windows 10 should work but is not tested.

Full detail is in [CHANGELOG.md](CHANGELOG.md).

---

## What was new in v1.2.0

**New features that save clicks.**

- **Download presets.** Save the current download options under a name, and apply them again in one click. Rename, delete, export and import presets as a JSON file. A preset never holds browser cookies or the proxy.
- **Automatic folders.** An optional setting puts each download into a subfolder: by site, by channel or uploader, or by upload month (YYYY-MM). It is off by default.
- **Start the queue at a set time.** The Queue tab has a "Start at..." button. The queue waits and starts on its own at that time. The app must stay open, in the window or in the tray. Stop all cancels the scheduled start.
- **A legal notice.** The About tab has a short Legal text, the app shows the notice once at the first start, and the Windows installer shows it before the install.
- **Hebrew and English:** counts of one item now read correctly, for example "1 valid URL".
- **Queue fixes:** the right-click menu now acts on the row you clicked. Stop all and Cancel stop a download sooner, and a cancel no longer shows a "Download error" notification.
- **Qt toolkit:** PySide6 6.12.1.

---

## What was new in v1.1.0

**A maintenance release: fixes and small improvements.**

- **Playlists with a missing video no longer crash the app.** A deleted, private or upcoming video in a YouTube playlist now shows "Unknown" as its duration.
- **The Info dialog no longer crashes on X and Facebook videos.** These sites give the video length as a decimal number.
- **Very long titles no longer stop a download on Windows.** The file name keeps the first 150 characters of the title, plus the video id and the extension. This fixes long Facebook reel titles.
- **Newer yt-dlp engine 2026.12.12** with YouTube fixes, and its matching challenge solver yt-dlp-ejs 0.9.0.
- **Hebrew:** the credits line in the About tab is shorter.
- **A notice for missing subtitles.** If you ask for subtitles and the video has none, or lacks some of the languages, the Activity log now says so, in English and Hebrew.
- **TikTok short links** (`vt.tiktok.com`) now count as the tested TikTok site.
- **Quieter log:** when a site refuses the preview thumbnail, the log has one warning line instead of a long error trace. The download is not affected.
- **Faster text checks:** two text patterns could get very slow on unusual input. They now run in one pass.
- **Ready for Python 3.15:** the app finds the system language without a function that Python 3.15 removes.
- **Builds:** the build files no longer ask for UPX compression. No release was ever compressed, so the files do not change.
- **More tests** for the update dialog and the Settings tab.
- **Dependency updates**, including a security update of filelock in the CI tools (not part of the app).

---

## What was new in v1.0.0

**The first stable release.**

- **Photo posts from Instagram and X.** A post with photos only, a carousel and the photos of a mixed post download as image files, next to the videos. Facebook photo posts show a clear "not supported" message, and a TikTok photo slideshow gives only its audio.
- **Help is one key away.** F1 opens the online guide (studio.nx1xlab.dev/guide.html) at the section of the open tab. Help links are in the About tab, the Advanced Download Options and the download error dialog. The guide also has ready-made prompts to ask an AI assistant for help.
- **Small things that make daily use easier:**
  - Remove one entry from the history (right-click, or the Delete key).
  - The Download tab remembers whether "More options" and the "Activity log" are open.
  - Batch links ask about duplicates once, for all of them.
- **Qt 6.12**, through the smaller PySide6-Essentials package.
- **Translations:** any language can be added with a spreadsheet; see docs/TRANSLATING.md. Help with new languages is welcome.

---

## What was new in v0.5.0

**A new interface, more control over downloads, and full Hebrew.**

- **A reworked interface.** The Download tab has a live "Now downloading" panel. The Queue tab has one clear toolbar, and History has search. A Dark or Light theme is saved in Settings, and the layouts fit a 1000x700 window.
- **Download and Add to queue.** Download starts at once, also while the queue is paused. Add to queue waits for the queue.
- **Advanced Download Options** in Settings:
  - Cookies from Firefox, for private and age-restricted videos. Firefox is the only browser offered: Chrome, Edge and Brave encrypt their cookies in a way that yt-dlp cannot read.
  - A proxy (http, https, socks5).
  - File name templates, such as "Uploader - Title".
  - A preferred video and audio codec, or a custom yt-dlp format string.
- **More sites work better.** YouTube, Instagram, TikTok, Facebook and X are marked "Tested"; other sites are "Experimental" and still download.
  - Posts with several videos (X, Instagram) are no longer shown as failed.
  - Quality presets fall back to the closest version when a site gives no height (Facebook).
  - A photo post gets a clear message. Photo downloads are planned for a later version.
- **Full Hebrew.** Every text in the app is translated, including error messages, format names and the Activity log. A guard test keeps new English text out.
- **Two crashes fixed.** Clicking Download twice on a playlist, and closing the app while a download did not stop, made the app close without warning on Windows.
- **Safer settings files.** Settings, history, queue and language files now carry a format version. An older file is migrated, and a damaged file is kept as `.bad` instead of being lost.
- **Bundled yt-dlp engine 2026.11.23.**

Tested on Windows 11. Windows 10 should work but is not tested.

Full detail is in [CHANGELOG.md](CHANGELOG.md).

---

## What was new in v0.4.0

**Fixes you notice, and a tray mode.**

- **Keep it running in the tray.** A new Settings option keeps the app in the system tray when you close the window. Downloads keep going, and the tray tooltip shows the progress. It is off by default. Ctrl+Q or Quit in the tray menu exits.
- **Downloading twice keeps both files.** A second download of the same video at the same quality is saved as `name (1).mp4`, then `name (2).mp4`. Before, it reused the same name.
- **No console window at launch.** On Windows, a console window no longer flashes for a moment when the app starts.
- **The app restarts after an update.** After the 0.3.0 to 0.3.1 update, the restarted app could fail with "Failed to load Python DLL". The update itself was installed. Updates from 0.3.x to 0.4.0 restart correctly.
- **YouTube on a clean Linux machine.** The Linux packages now download Deno on first start (or use one you already have). Deno is needed for YouTube's challenge checks.
- **More Hebrew.** Notifications and the status in the Queue and History tabs are translated.

Full detail is in [CHANGELOG.md](CHANGELOG.md).

---

## What was new in v0.3.1

**Real Linux packages.**

- **Install it like a normal Linux app.** Each release now has a `.deb` for Debian, Ubuntu and Mint, an `.rpm` for Fedora and openSUSE, and an AppImage that runs on any distribution. The `.tar.gz` with `install.sh` is still available.
- **FFmpeg comes with the package.** The `.deb` and `.rpm` pull in FFmpeg from your distribution and add YT-DLP Studio to your app menu.
- **Removing it keeps your data.** Removing or purging the package keeps your settings and history in `~/.config/YT-DLP Studio`.
- **Updates match how you installed.** The update dialog offers the `.deb`, `.rpm` or AppImage that matches your copy, and tells you the next step.
- **The "Enable Desktop Notifications" setting works.** Before, the checkbox did nothing.
- **The tray menu is translated** into Hebrew.

Not tested yet: a real `dnf install` on Fedora or openSUSE, and a double-click launch of the AppImage on a desktop. CI builds and checks every package on Ubuntu. Full detail is in [CHANGELOG.md](CHANGELOG.md).

---

## What was new in v0.3.0

**An installer, and updates that replace the app.**

- **Install it like a normal Windows app.** Download `YT-DLP-Studio-Setup-0.3.0.exe` and run it. It needs no admin rights and adds a Start-menu shortcut. The portable EXE and ZIP are still available.
- **Updates install themselves.** If you used the installer, accepting an update now installs it and restarts the app. No second copy in your Downloads folder.
- **Uninstalling keeps your data.** Your settings and download history stay, unless you choose to delete them.
- **Your queue survives a restart.** Close the app with downloads waiting, and they are still there next time.
- **Retry failed downloads** with one click, or let the app retry a dropped connection once on its own.
- **Notifications work.** You now get a notice when a download finishes.
- **Newer download engine and tools:** yt-dlp 2026.10.26 (with the latest YouTube fixes), Deno 2.9.8 and FFmpeg 9.0.2.
- **The real file name everywhere.** The Queue tab, notifications and "Open file" now use the actual file, and the History tab finally records your downloads.

Coming from v0.2.x? Install with the new installer once; after that, updates install themselves. Your settings and history carry over. Running from source now needs Python 3.11 or newer.

---

## What was new in v0.2.0

**Linux (Ubuntu) desktop support.** This release adds an officially built and published Linux package alongside the Windows EXE.

- New `yt-dlp-studio-<version>-Linux.tar.gz` release artifact: a self-contained PyInstaller binary plus a desktop-integration bundle.
- `install.sh` adds YT-DLP Studio to the Ubuntu application menu / dock (icon + `.desktop` launcher) with no root required; `uninstall.sh` removes it.
- The in-app updater is now Linux-aware: it downloads the Linux archive and reveals it in the file manager instead of trying to run a Windows installer.
- Platform-aware FFmpeg/Deno resolution, a signed build-provenance attestation for the Linux binary, and a Linux build leg in CI so Linux regressions are caught before merge.

See [CHANGELOG.md](CHANGELOG.md) for the full list, including the frozen-build `NameError` fix.

---

## Installation

### Windows
Download `YT-DLP-Studio-Setup-<version>.exe` from the [Releases page](https://github.com/NX1X/yt-dlp-studio/releases) and run it. It needs no admin rights. FFmpeg and Deno are bundled, so there are no dependencies.

For a portable copy, download `yt-dlp-studio-<version>-Windows.zip`, extract it and run `yt-dlp-studio.exe`.

### Linux (any glibc 2.35+ distro, not just Ubuntu)

Pick the file for your distribution from the [Releases page](https://github.com/NX1X/yt-dlp-studio/releases):

| Distro | File | Install |
|--------|------|---------|
| Debian / Ubuntu / Mint | `yt-dlp-studio_<version>_amd64.deb` | `sudo apt install ./yt-dlp-studio_*_amd64.deb` |
| Fedora / openSUSE | `yt-dlp-studio-<version>-1.x86_64.rpm` | `sudo dnf install ./yt-dlp-studio-*.rpm` |
| Any distro | `YT-DLP-Studio-<version>-x86_64.AppImage` | `chmod +x YT-DLP-Studio-*.AppImage`, then run it |

The `.deb` and `.rpm` pull in FFmpeg. For the AppImage and the archive below, install FFmpeg yourself first.

Or use the archive:
```bash
# Install FFmpeg with your package manager (required):
#   Debian/Ubuntu: sudo apt install ffmpeg
#   Fedora/RHEL:   sudo dnf install ffmpeg
#   Arch:          sudo pacman -S ffmpeg
#   openSUSE:      sudo zypper install ffmpeg
tar -xzf yt-dlp-studio-*-Linux.tar.gz
./install.sh                                 # installs to ~/.local, no root
```
Then launch from your app menu or run `yt-dlp-studio`. `install.sh` prints the right FFmpeg command for your package manager if it's missing. Deno is downloaded automatically on first run. Run `./uninstall.sh` to remove it.

### From source (developers)
```bash
git clone https://github.com/NX1X/yt-dlp-studio.git
cd yt-dlp-studio
pip install -e .
python launcher.py
```
Requires Python 3.11+. On Linux, install FFmpeg first (`sudo apt install ffmpeg`).

---

## System Requirements

- **OS:** Windows (64-bit; tested on Windows 11, Windows 10 should work but is not tested), or 64-bit Linux with glibc 2.35+ (Ubuntu 22.04+, Debian 12+, Fedora 36+, Mint 21+, Arch, and most 2022-and-later distributions)
- **RAM:** 512 MB minimum, 2 GB recommended
- **Disk:** 200 MB for the app + space for downloads
- **Internet:** Required for downloads
- **Linux only:** system FFmpeg (`sudo apt install ffmpeg`)

macOS support is on the roadmap (see [ROADMAP.md](ROADMAP.md)).

---

## Known Limitations

- The Windows EXE is not code-signed, so SmartScreen may warn.
- Cookies come from Firefox only. Chrome, Edge and Brave encrypt their cookies in a way that yt-dlp cannot read on Windows.
- Photo posts download from Instagram and X only. Facebook photo posts are not supported, and a TikTok photo slideshow gives only its audio.
- Five sites are tested before every release: YouTube, Instagram, TikTok, Facebook and X. Every other site that yt-dlp supports is experimental.
- There is no macOS build.

If you hit something unexpected, please open an [issue](https://github.com/NX1X/yt-dlp-studio/issues).

---

## Support

- **Bug reports & feature requests:** [GitHub Issues](https://github.com/NX1X/yt-dlp-studio/issues)
- **Questions:** [GitHub Issues](https://github.com/NX1X/yt-dlp-studio/issues) (GitHub Discussions is not enabled)
- **Log file location:** Windows `%APPDATA%\YT-DLP Studio\yt-dlp-studio.log`, Linux `~/.config/YT-DLP Studio/yt-dlp-studio.log`

---

## License

Apache License 2.0 - see [LICENSE](LICENSE).

---

**YT-DLP Studio** is part of the [NXTools](https://nx1xlab.dev/nxtools) collection by NX1X.
