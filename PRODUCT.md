# Product

## Register

product

## Users

Everyday Windows users who want to save a video or its audio from the web: a music track, a clip, a talk, a playlist. They arrive with a link already copied, want the file in a folder they know, and want to get back to what they were doing. They are not command-line users. "No browser extensions, no command line" is the whole promise.

## Product Purpose

Rippr is a single-window desktop app around yt-dlp and FFmpeg. Paste or drop a link, see what it is, choose quality and format, and the file lands in your folder with live progress. Success is the gap between "I have a link" and "the file is in my folder" being as short, legible and trustworthy as possible, including when a site fails, the network drops or the app is closed mid-download.

## Brand Personality

Fast, punchy, a little rebellious: you *rip* media off the web. Confident and direct, never fussy. Three words: **decisive, tactile, unmistakable.** The interface should feel like a purpose-built tool, not a generic utility. Emotional goal: the quiet satisfaction of a capture landing instantly.

## Anti-references

- The generic blue or grey "downloader app" with a card and a progress bar. Rippr wears its red identity instead.
- Adware-style freeware download managers: cluttered, untrustworthy, banner-laden.
- Over-decorated SaaS dashboards: gradient text, glassmorphism, hero-metric templates.

## Design Principles

1. **Own the red.** The brand mark is vivid red and the product wears it, on the Rip action, focus, progress and the "ripping" pulse. Red is never spent on errors, so a failure never reads as the brand.
2. **The capture is the hero.** The paste stage is the centre of gravity. Everything else is secondary, and the fastest path from link to file wins.
3. **Show before you save.** A link is read before anything downloads: title, thumbnail, length and the qualities that video really has, with sizes. No guessing at "1080p" for a video that tops out at 720p.
4. **State you can read at a glance.** Every download says where it is (queued, ripping, saved, failed, interrupted) with words, an icon and color together. The header pulse gives the app's state: "Ready" or "Ripping 2 · 8.7 MB/s".
5. **Nothing gets lost.** Closing asks first while downloads run, interrupted downloads resume, cancelling cleans up, removal can be undone, and settings and history survive restarts.
6. **Native and offline-robust.** System fonts, no web-font dependency, full dark and light parity following the Windows theme, and a window that paints instantly with no blank flash.

## Accessibility & Inclusion

- WCAG AA contrast measured for every text color in both themes; control borders meet 3:1 (figures in DESIGN.md).
- `prefers-reduced-motion`: loops, sweeps and the thumbnail flight are dropped, and transitions become instant.
- `forced-colors` (Windows high contrast): controls get system-color borders, and Rip, switches and progress bars use Highlight.
- Keyboard: Enter rips, Esc clears the link, Ctrl+V pastes a link anywhere, Ctrl+L focuses the link box, Ctrl+, opens Settings, arrow keys move through menus. Every control has a visible focus ring.
- Status is never color alone: each state has a label and an icon (color-blind safe).
- Copy is plain and specific: errors say what happened and what to try ("Nothing found at this link. The page may have moved or been deleted.").
