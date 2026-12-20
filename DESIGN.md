# Design

Visual system for Rippr v2. The page is `rippr/ui/` (`index.html`, `styles.css`, `app.js`), rendered by pywebview in Edge WebView2. Python inlines the CSS and JS into one document at launch, with the settings already in place, so the window paints its final state on the first frame. The theme follows Windows unless Settings picks one, and the native title bar is recolored to match.

## Theme

Dark-first product tool that **owns its brand red**. Surfaces are near-black neutrals tinted toward the brand hue (OKLCH hue 22), so the greys feel related to the red rather than cold. The light theme is a full-parity near-white with the same tint, not cream. Strategy: **Restrained**. Tinted neutrals carry the surface and one saturated red carries identity, kept for Rip, focus, progress and the ripping pulse. Errors use rose, so a failure never reads as the brand.

## Color

Tokens are CSS custom properties in `:root` (shared) and `[data-theme="dark"]` / `[data-theme="light"]`, written in OKLCH.

### Shared
- `--brand` `#fd1b24`: the logo red, used for progress, the pulse LED and focus rings.
- `--fill` `oklch(57.5% .232 27)` ≈ `#e2071b`: the Rip button fill, with `--fill-hover` and `--fill-press` stepping darker. White on `--fill` is **4.92:1** (5.56:1 on hover).

### Dark
- Surfaces: `--bg` `#110d0d` · `--stage` `#1a1414` · `--well` `#0c0808` (the link field) · `--btn` `#282120` · `--raised` (menus, drawer).
- Text: `--text` `#f4efee` · `--text-2` `#c5bbba` · `--text-3` `#a09595`.
- Accents: `--red-text` `#fd7468` · `--ok` `#6ad895` · `--err` `#f18db5` · `--warn` `#f0be67`, each with a `-soft` tint for backgrounds.
- Lines: `--line`, `--line-2`, `--line-strong` (field and switch borders).

### Light
- Surfaces: `--bg` `#fbf8f8` · `--stage` `#ffffff` · `--well` `#f8f5f4` · `--btn` `#f6f1f1`.
- Text: `--text` `#1f1717` · `--text-2` `#4f4544` · `--text-3` `#6a5f5e`.
- Accents: `--red-text` `#c51e21` · `--ok` `#00753e` · `--err` `#b03068` · `--warn` `#945a00`.

### Contrast (WCAG, worst case across bg, stage, well and button surfaces)

| Token | Dark | Light |
| --- | --- | --- |
| `--text` | 13.86 | 15.71 |
| `--text-2` | 8.43 | 8.29 |
| `--text-3` | 5.46 | 5.52 |
| `--red-text` | 5.93 | 5.23 |
| `--ok` | 8.95 | 5.20 |
| `--err` | 6.94 | 5.42 |
| `--warn` | 9.28 | 5.05 |
| `--line-strong` on stage | 3.07 | 3.12 |

Every text color passes AA (4.5:1). Control borders meet the 3:1 non-text minimum.

## Typography

One family, the Windows UI stack: `Segoe UI Variable Text` for UI and `Segoe UI Variable Display` for headings and the wordmark, falling back to `Segoe UI` and `system-ui`. `Cascadia Mono` only for the per-download log. Fixed px scale, no fluid type.

- Wordmark 18px/700. Empty-state title 20px/600 Display, balanced.
- Link field 16px/500. Rip button 16px/700 Display.
- Preview title 15.5px/600 Display. Download title 14px/600.
- Controls and buttons 13px/600. Meta lines and small buttons 12.5px. Body 14px/1.45.

## Components

- **Header**: logo and wordmark. The **pulse** pill reads "Ready" or "Ripping N · speed", with a red LED that pings while active. The Settings button sits beside it.
- **Stage**: the raised panel holding everything needed to start a download.
  - **Link field**, 56px tall in a `--well` inset, with a leading link icon and a clear button.
  - **Rip** button in `--fill`, disabled until there's a usable link.
  - **Clipboard chip** offering a link found on the clipboard.
  - **Preview**: 16:9 thumbnail with a duration badge, title, site and uploader. A skeleton shimmer shows while loading. Friendly error copy replaces it when a link can't be read. A playlist switch appears for links inside a playlist.
  - **Options bar**: Video/Audio segmented control, then the Quality and Format picks (native `select` styled as a chip with the current value, and Quality options list the real sizes), the Subtitles toggle chip, and the folder button with a popover of recent folders.
- **Downloads list**:
  - Each row has a 16:9 thumbnail with a duration badge, and an audio badge for audio rips.
  - Then the title and a meta line: status LED, percent, size, speed and time left while running; "Saved · 18 MB · MP3 · YouTube · just now" when done.
  - Running rows carry a progress bar, with an indeterminate sweep while merging or converting.
  - Contextual actions: Open and Show in folder when saved, Retry when failed, Cancel while running, and a "…" menu with Copy link, Show log and Remove from list.
  - Header: count and "Clear finished".
- **Banners** above the list for things that need attention: a missing helper with a one-click install and progress, interrupted downloads to resume, an engine or app update.
- **Empty state** teaches the one gesture: a red download glyph, "Paste a link to start", the Ctrl V keys, and drag-and-drop.
- **Settings drawer**, a modal dialog with these sections:
  - Downloads: folder, downloads at once, start on paste, video ID in file names.
  - Video and audio: subtitle language, cover art.
  - Sign-ins: which browser to borrow from.
  - Appearance: theme.
  - Download engine: version, auto-update, roll back.
  - Helpers: FFmpeg and JavaScript runtime status and install.
  - About.
- **Toasts** at the bottom for undoable actions ("Removed “Me at the zoo”", with Undo).
- **Drop veil**: a blurred, near-opaque layer with "Drop to rip" while a link is dragged over the window.
- **Quit dialog** when closing with downloads running.

States covered per control: default, hover, pressed, focus-visible, disabled, loading. Z-index scale: `--z-ghost` 20 → `--z-veil` 30 → `--z-toast` 60. Menus and dialogs use the top layer (popover and `<dialog>`).

## Layout

Single column, `--max: 920px`, `--gutter: 24px`. Radii `--r-sm` 6 · `--r-md` 10 · `--r-lg` 14 · `--r-xl` 18. Below 760px the gutter drops to 16px, chip and pick labels hide (values stay), thumbnails shrink to 96–112px, and row action buttons go icon-only. Long titles truncate with an ellipsis and never push actions off the row.

## Motion

Ease `cubic-bezier(.22, 1, .36, 1)`. Durations `--t-fast` 120ms, `--t` 180ms, `--t-slow` 260ms. Motion conveys state only:

- On Rip, the preview thumbnail flies into its new row in the list.
- The pulse LED pings while ripping. Indeterminate progress sweeps. Skeletons shimmer while a link is read.
- New rows rise in. Toasts slide up. The drop veil fades in, and its glyph bobs.

`prefers-reduced-motion: reduce` collapses all of it to instant changes, with no flight, loops or shimmer.
