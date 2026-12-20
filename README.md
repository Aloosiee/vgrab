# vgrab

A Windows app that downloads videos from a link. The link can be a single video, a playlist or channel, a whole course, or any web page with a video on it. It is built on [yt-dlp](https://github.com/yt-dlp/yt-dlp), so it works with the roughly 1,800 sites yt-dlp supports, plus pages that only embed a player.

## Install

Download `vgrab-setup-x.y.z.exe` from the [latest release](https://github.com/Aloosiee/vgrab/releases/latest) and run it. Admin rights aren't needed; it installs for your user only.

On first start, vgrab checks for ffmpeg and Deno. If either is missing, it offers to download it from its official GitHub release. ffmpeg is needed for every download; Deno is only needed for YouTube.

## Use

Paste one or more links and press Download. You can also drag links onto the window. Everything waits in the queue, and the Downloads tab shows live progress and a log.

- **Single video:** saved as `<title>.mp4`. A direct link to a file is named after the file. If a different video already has that name, the new one is saved as `<title> (2).mp4`.
- **Playlist or course:** gets its own folder, with files numbered in the site's order and one subfolder per chapter.
- **Videos behind a login:** sign in on the site in your browser first. vgrab reads that browser's login automatically, or you can pick one under "Logins from". Use Firefox, Zen, LibreWolf or Floorp; on Windows, Chrome, Edge and Brave lock their cookies so other programs usually can't read them.
- **Downloading a link again:** only what's missing or damaged is downloaded. Every saved file is checked to make sure the sound and picture are both there from start to end.
- **Server errors:** if pieces fail on the server, vgrab retries them, fills what's still missing from another quality (or with silence or black so the sound never drifts), and records that in the file. Failed videos are retried twice, 10 minutes apart.
- **Format:** the default is H.264 MP4, which plays everywhere. If a site offers H.264 at 1080p or more, vgrab takes it rather than converting a 4K VP9 version for hours. "Original format" keeps the best version as-is.
- **Options:** "Make files smaller" re-encodes to the smallest file that still scores VMAF 95. Subtitles, a quality limit and zipping a playlist or course folder are also available.

The History tab lists past downloads. You can open the folder of any of them or download it again. Tools > Check a folder re-checks videos you already have.

## Updates

- **The app:** when a new release is published here, a green "Update to x.y.z" button appears in the status bar. Help > Check for updates checks right away. The update downloads the new installer, runs it, and restarts vgrab.
- **Site support:** sites change more often than the app does. Use Tools > Update yt-dlp, or the Update button under Settings > Components. This gets the newest yt-dlp from PyPI without reinstalling the app.

## Command line

The installer also adds `vgrab-cli.exe`, and an optional task puts it on PATH. For example: `vgrab-cli <link> [--max-height 1080] [--original] [--shrink] [--subs] [--items 1-5] [--zip] [--check FOLDER] [--update]`. Run `vgrab-cli --help` for everything.

## Limits

DRM-protected video (Netflix, Disney+, some Vimeo and Udemy videos) can't be saved; vgrab says so instead of failing silently. Use it for videos you have the right to download.

## Building

```
python -m venv .venv
.venv\Scripts\pip install -r requirements-build.txt
winget install --id JRSoftware.InnoSetup -e
.venv\Scripts\python build\build.py
```

The installer is written to `dist\`. To publish a release, bump `APP_VERSION` in `core/version.py`, commit, and push a tag such as `v1.0.1`. GitHub Actions then builds the installer and attaches it to the release, and installed copies offer the update.

## Tests

```
.venv\Scripts\pip install -r requirements-test.txt
.venv\Scripts\python -m pytest tests
```

ffmpeg must be on PATH. The tests generate short videos, serve them from a web server on 127.0.0.1 in about 35 different ways (direct files, HLS, DASH, encrypted HLS, players in pages and iframes, feeds, servers that drop pieces), and run `vgrab.py` against each one. Add `-m "not slow"` to skip the test that waits through about two minutes of server retries.

To run from source without building, use `vgrab.bat` (command line) or `vgrab-app.pyw` (the app).
