# Rippr v2 rebuild: design

Date: 2026-12-20. Status: built and verified. The owner asked for a full rebuild ("change whatever you want, needs to run properly") and left every decision to the builder. The calls below are the builder's.

## Intent

Rippr 1.x was a single 1,200-line `app.py`: a Flask server on localhost, a pywebview window pointed at it, and the whole UI as one HTML string. It worked, but:

- settings lived in the webview's `localStorage`, which pywebview wipes on every launch, so nothing survived a restart;
- a download could not be resumed, and cancelling left partial files behind;
- the bundled yt-dlp froze at build time, so sites broke until the next release;
- quality choices were guesses ("1080p" offered for a 720p video);
- errors were yt-dlp's CLI text.

v2 keeps the promise (paste a link, get the file, no command line) and the brand ("own the red", the capture stage). It replaces everything underneath.

## Goals

- Runs properly as a single `Rippr.exe`, starting in about 2 seconds, with no console window and nothing to install.
- Downloads never get lost: confirm on quit, resume after restart, clean cancel, undoable removal, no silent duplicates.
- Honest choices: probe the link first and offer only the qualities it has, with sizes.
- Keeps working when sites change: the engine updates itself without a new Rippr release.
- Errors a person can act on.
- A UI that is distinctive, accessible (AA contrast, keyboard, reduced motion, high contrast) and at home on Windows.

## Non-goals

- macOS or Linux builds. The window code is Windows-specific: title-bar color, taskbar progress, single instance.
- Bundling FFmpeg or a JS runtime in the exe. That would triple its size and slow every launch, so they are found on the PC or installed on request instead.
- Format-level control (codecs, bitrates). Rippr offers tiers and containers. yt-dlp is there for everything else.

## Approaches considered

1. **Keep Flask plus a localhost page and refactor.** Least change, but it keeps a web server the app doesn't need: a port that can clash, and a surface other local software can reach.
2. **Native toolkit (Qt or WinUI via Python).** Native widgets, but a much heavier build, and the expressive brand UI would be harder to build in it.
3. **pywebview with the js_api bridge and no server (chosen).** Same WebView2 renderer as v1, so the HTML/CSS craft carries over. The page calls Python directly and Python pushes state to the page. No port, no HTTP, a smaller exe.

## Architecture

`main.py` → `rippr.main`: logging, a single-instance mutex (a second launch focuses the first window), the engine, then the window.

| Module | Role |
| --- | --- |
| `bootstrap` | Picks which yt-dlp to import: a verified newer copy from the data folder, else the bundled one. |
| `updater` | Fetches newer yt-dlp wheels from PyPI (SHA-256 checked), checks they fit this build, and supports roll back. |
| `engine` | Job queue with one `YoutubeDL` and one thread per job, hooks for progress and post-processing, cancel and resume, duplicate detection, cleanup of exactly the files a job created. |
| `formats` | Turns the format list into tiers. A tier is the 16:9-equivalent height, `max(short side, long side × 9/16)`, which matches YouTube's own labels for portrait and widescreen video. Also builds the format spec, which caps the long side so a chosen tier can't pull a bigger widescreen stream. |
| `errors` | Maps yt-dlp failures to a title, a hint and an optional action. |
| `cookies` | Borrows browser sign-ins only when a site asks, trying Firefox first because Chrome and Edge seal theirs. |
| `components` | Finds or installs FFmpeg and a JS runtime (verified downloads into the data folder). |
| `settings` | Settings and history as JSON files, written atomically, every value validated. |
| `app` | The window: builds the page (CSS and JS inlined, boot state embedded), the `Api` bridge, a batched emitter, a navigation guard, native title-bar and taskbar integration. |
| `winutil`, `paths`, `netutil`, `links` | Win32 helpers, data locations, HTTPS with digests, link extraction from pasted text. |

The UI (`rippr/ui/`) is plain HTML, CSS and JS with no framework or build step. `ui/dev/mock.js` fakes the bridge so the page can be designed in a browser. It is stripped at runtime and left out of the exe.

Two pywebview behaviors shaped the bridge:

- pywebview re-injects its bridge after every navigation, cancelled ones included. That orphaned calls still in flight, so the page keeps pending callbacks across re-injection, and mouse back/forward are suppressed.
- Each API call runs on its own thread, so `Api` holds no state. Everything lives in the engine and the stores.

## Verification

- 67 unit tests cover link parsing, error mapping, tiers and the real yt-dlp format selector run offline, settings validation, engine cleanup rules, and the page and bridge contract.
- A browser mock renders 16 scenes in both themes, at narrow and wide sizes, with reduced motion and forced colors.
- End-to-end runs of the real window from source:
  - video and audio downloads, a duplicate, a bad link, the navigation guard, the theme and the quit dialog;
  - after a restart: history restored, a resumed download, a clean cancel.
- On the built exe: `--selftest` (probe, MP4, MP3, impersonation targets, a TikTok download) and `--uitest`.

## Left to the builder of later versions

- Code signing, which would quiet SmartScreen on first run.
- An auto-updater for Rippr itself. Today it links to the new release.
- Right-click menu contents and the taskbar progress visual were only checked for "no errors", not by eye.
