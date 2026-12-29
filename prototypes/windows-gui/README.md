# Freefall for Windows · GUI design study

Five working, compact interface prototypes for a Windows front end to the Freefall fork. Each one keeps the small popover footprint of the Mac app (about 398–400 px wide) and explores a different personality for the same voice-first companion.

![Five Freefall design directions: Ember Glass, Aurora, Orbit, Mochi and Field Notes](screenshots/00-overview.png)

## Try them

Open [`index.html`](index.html) in Chrome or Edge and choose a card. Each prototype is a self-contained page that also opens directly; no server, build step, install or internet connection is needed.

| # | Direction | Mood | What stands out |
| --- | --- | --- | --- |
| 01 | **Ember Glass** | Faithful · dark glass | Closest to the official Mac popover: charcoal frosted surfaces, ember-orange mic and warm light. |
| 02 | **Aurora** | Light · soft sunrise | Luminous white glass over lavender, peach and coral, with generous rounded shapes and a calm pastel flow. |
| 03 | **Orbit** | Technical · sci-fi HUD | A mini instrument panel: deep navy, orbital mark, cyan telemetry and amber highlights. |
| 04 | **Mochi** | Playful · soft clay | A friendly little sidekick with a smiling peach mascot, squishy pastel controls and a dollop of colour. |
| 05 | **Field Notes** | Calm · editorial paper | A textured ivory card on a dark forest desk, serif headlines, monospaced details and an orange setting sun. |

## What works in every prototype

- **Voice preview.** Click the orange mic or press `Ctrl+Space`. A live-type transcript rolls into the input, then starts a new task on its own. Press `Esc` while it is listening to pause, or click the mic again to finish early.
- **Three modes.** Dry-run, Background and Drive are selectable; the active tab and the description beneath it change. These are interface previews, not three real execution engines yet.
- **Live task card.** The sample task, **Meeting notes in Notepad**, shows a ticking timer and a five-step timeline: completed steps get a check, the current step shows a countdown, and pending steps wait their turn. When it finishes, the status reads Done and Stop disappears.
- **Stop and resume.** Stop pauses the timer and progress; press Resume to continue. `Esc` pauses an active task when Settings is closed.
- **Auto-approval preview.** Turn the orange Auto switch off in the footer (or in Settings). The next task runs until an ordinary click needs permission, then shows **Waiting for you** and a small Allow / **Not now** box. Allow continues that one step; Not now skips the click and carries on. Switching Auto back on while it waits releases the step immediately. The badge on the auto-approved step disappears while Auto is off.
- **Settings sheet.** Click the sliders button to open. The Auto switch here and the footer switch stay in sync, the trust line updates, and the back arrow or `Esc` closes the sheet. **Always ask before harm** is shown locked on; local Whisper voice is labelled as planned for the Windows build.
- **Your own request.** Type anything into the input and press `Enter` to watch the canned timeline restart for that prompt. Titles are capped at 42 characters.

### What this is not yet

These are **working interaction prototypes**, not the finished Windows app. Voice is simulated with a scripted transcript; there is no microphone capture, transcription, model request or text-to-speech. Timelines, approval prompts and settings are front-end simulations: nothing is clicked, typed, paid for, sent or deleted. The prototypes are not yet connected to the Python brain, Rust client, Windows input executor, a real Whisper process or the local OpenCode Go bridge. Product integration starts only after a direction is chosen.

## Checked

- All five pages load offline in Chrome with their bundled local fonts and show no console or page errors.
- Each page passes the same **46-check browser interaction audit** (230 checks across the study), covering timer tick and pause, mode tabs, Stop/Resume, Settings sync, simulated voice, automatic completion, waiting with Auto off, Allow, Not now, turning Auto back on to release a waiting click, and keyboard controls.
- Default task titles fit without truncation. The gallery overview is rendered at 1680 × 1000 px.

## Files

```text
windows-gui/
├── index.html                  ← open this first: visual gallery
├── 01-ember-glass.html
├── 02-aurora.html
├── 03-orbit.html
├── 04-mochi.html
├── 05-field-notes.html
├── fonts/                      ← local WOFF2 fonts and their licences
└── screenshots/
    ├── 00-overview.png         ← all five side by side
    └── 01-… through 05-…png    ← 1280 × 1640 screenshot of each direction
```

Shared behaviour lives in the small inline script at the bottom of each file; each page keeps its own CSS so a direction can be lifted into the real app without untangling the others. The gallery only links to them and shows their screenshots.

## Fonts

Bundled locally for offline preview under the SIL Open Font License 1.1: [Inter](https://fonts.google.com/specimen/Inter), [Manrope](https://fonts.google.com/specimen/Manrope), [Space Grotesk](https://fonts.google.com/specimen/Space+Grotesk), [JetBrains Mono](https://fonts.google.com/specimen/JetBrains+Mono), [Nunito](https://fonts.google.com/specimen/Nunito), [Newsreader](https://fonts.google.com/specimen/Newsreader) and [DM Mono](https://fonts.google.com/specimen/DM+Mono). Licence texts are in [`fonts/licenses/`](fonts/licenses/). Freefall itself is MIT licensed.

## Next

Pick a direction (or a deliberate mix, such as Ember Glass structure with the Field Notes palette). That choice sets the visual language for the actual Windows build: the desktop window, the real voice pipeline and push-to-talk, the live brain connection, and the permission rules behind Auto.
