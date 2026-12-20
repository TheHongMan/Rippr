# Rippr

A fast, no-fuss Windows app for saving video and audio from YouTube, TikTok, Instagram, X, Reddit, SoundCloud and [hundreds of other sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md). Copy a link, press Ctrl+V anywhere in the window, hit **Rip**. No browser extensions, no command line.

Built on [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [pywebview](https://pywebview.flowrl.com/).

![Rippr with a download in progress and two finished downloads](docs/screenshot.png)

## Download

Get `Rippr.exe` from the [latest release](https://github.com/TheHongMan/Rippr/releases/latest) and double-click it. There is nothing to install. It uses the WebView2 runtime that comes with Windows 11 and with Microsoft Edge on Windows 10.

## What it does

- **See it before you save it.** Paste a link and Rippr shows the title, thumbnail and length, plus the qualities that video really has, each with its file size.
- **Video** as MP4, MKV or WebM, from 144p up to 8K. **Audio** as MP3, M4A, Opus, FLAC or WAV, with the cover art and tags filled in.
- **Subtitles** in the language you pick, falling back to auto-generated captions when that's all there is.
- **Playlists.** Paste a playlist link to save the whole thing. A video link from inside a playlist offers a switch to save the whole playlist instead.
- **Several downloads at once**, with live speed and time left, and progress on the taskbar icon.
- **Nothing gets lost.** Closing Rippr mid-download asks first. Interrupted downloads resume where they stopped next time. Cancelling cleans up the partial files. Removing a finished download from the list can be undone.
- **No duplicates.** If the file is already in your folder, Rippr says so instead of downloading it again.
- **Sites that need a sign-in** (Instagram, X, Facebook, private videos): Rippr borrows the sign-in from your browser, but only when a site asks for it. Firefox works best, because Chrome and Edge lock their sign-ins while they're open.
- **Keeps working when sites change.** The download engine updates itself in the background. If an update ever causes trouble, Settings can roll it back.
- **Helpers on demand.** FFmpeg (needed for HD video and audio conversion) and a JavaScript runtime (needed for every YouTube quality) are used if your PC already has them. If not, Rippr offers a one-click install.
- Follows your Windows light or dark theme, remembers its window size, and supports keyboard use, reduced motion and high-contrast mode.

Settings, history and logs live in `%LOCALAPPDATA%\Rippr`. Downloads go to your Downloads folder unless you choose another.

## Building from source

You need Python 3.11 or newer on Windows.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m rippr            # run from source
.venv\Scripts\python -m pytest           # tests
.venv\Scripts\pyinstaller Rippr.spec --noconfirm   # build dist\Rippr.exe
```

The built exe can check itself:

```powershell
dist\Rippr.exe --selftest $env:TEMP\rippr-selftest    # probe and download a short video and its audio
dist\Rippr.exe --uitest $env:TEMP\rippr-uitest.json   # open the window and check that it works
```

Each writes a report (`report.json`, or the file you name). The engine self-test also counts browser-impersonation targets, which TikTok needs. A count of 0 means the build is missing `curl_cffi`.

### Working on the interface

The page lives in `rippr/ui/` (`index.html`, `styles.css`, `app.js`). Open `rippr/ui/index.html` in Edge or Chrome to work on it without Python: `ui/dev/mock.js` stands in for the app, and `?state=` picks a scene: `empty`, `busy`, `probe`, `playlist`, `error`, `settings`, `quit`, `drop` or `menu`. Add `&theme=light` or `&theme=dark` to force a theme. The mock is stripped out when the app loads the page and is left out of the exe.

## License

MIT
