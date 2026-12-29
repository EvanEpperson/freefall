# Freefall · Ember Glass

A small Windows desktop companion for Freefall, built in the Ember Glass direction. It is a real front end for Freefall's planner, screen awareness, safety gate and input executor — not a mockup.

![Ember Glass after a real live task: the browser address-bar Return was approved automatically](docs/ember-glass-done.png)

## Use it

Open **Freefall Ember Glass** from the Start Menu. The checked-in launcher and installer live here; the installed shortcut runs this checkout's `.venv-ember` Python environment. The original Program Files preview and live shortcuts are separate and were left untouched.

- **Type a request**, then press Enter. Example: `Open Notepad and type hello`.
- **Talk instead:** hold Ctrl + Space while speaking, then release. Or click the microphone to start and click it again to finish. A transcript starts the task automatically when the app is idle.
- **Stop / cancel:** Esc cancels a recording. Esc closes Settings first, then stops a working or waiting task. The red Stop button stops the active task; when a task is stopped or fails, that button becomes **Dismiss** and returns the card to idle. A completed card stays visible until you enter another request.
- **Settings:** click the sliders or press Ctrl + comma. The settings sheet includes Auto, voice availability, and Quit. Closing the window with the tray available hides it; click the tray icon to show or hide it, or use its Quit menu. If no tray is available, Quit in Settings exits.
- **Move it:** drag the header. The window begins near the upper-right corner and remembers no position between launches.

## Three modes

| Mode | What actually happens |
|---|---|
| **Dry-run** (default) | The real model, screen reading, safety checks and plan run, but Windows input is a dry-run backend. Nothing is clicked or typed. Request text and screen frames go to the configured model provider. |
| **Ask** | Real Windows input through Freefall. Auto is ignored. Whenever Freefall's safety gate requests confirmation, the card shows what it wants to do and waits for **Allow once** or **Not now**. Some low-risk actions are allowed directly by the gate without a prompt; others may be denied outright. |
| **Drive** | Real Windows input. With Auto on (the default), Auto may answer *yes* to the first low-risk click on a named control (up to six clicks per task), or to **one plain Enter in the focused address bar of Chrome, Edge, Brave or Chromium**. If you spoke while your browser was in front, Ember first brings that same window back and makes a best-effort attempt to restore its address-bar caret. Repeats and other steps follow Freefall's safety gate. With Auto off, every gated prompt waits for you. Prefer Ask when you want to review each gated action. |

### What Auto can approve — and what it cannot

Auto is deliberately narrower than a blanket `--yes` flag. It works only in **Drive** with **Auto on**. Freefall's real safety gate scores each action, keeps its built-in allow/deny rules, and still allows or denies other low-risk commands directly. Ember can answer two specific kinds of gate prompt, under the conditions below.

**Ordinary clicks.** Ember wraps a click the gate already allowed into a reviewable confirmation. Auto may release `click`, `double` or `double_click` only when the gate did not force or deny it, its explicit numeric risk is finite and strictly below **0.35** (missing, NaN, bool and higher scores never qualify), its reason is non-empty, and the review came from Ember's own checkpoint rather than a question the upstream gate chose to ask. Windows UI Automation must also confirm that the live click point is inside a visible, enabled, named control with a routine role such as button, hyperlink, menu item, tab, split button or editable field. The check resolves the mapped point through the selected display, rejects coordinates outside the captured frame, and ignores anything owned by Ember Glass itself. Every reported target name, the window context and the raw+resolved action must avoid the conservative danger words in `DANGEROUS_TARGET` (for example pay, send, delete, publish, login, password, checkout, confirm, reset, run). Missing, malformed, offscreen or ambiguous evidence means **ask the person**, never auto-allow.

**One address-bar Enter.** A plain Return with no modifiers or other keys may be released when it is a gate confirmation with a finite numeric risk at least 0 and strictly below **0.35**, and Windows UI Automation proves keyboard focus is in a real browser omnibox. The focused element must be an enabled, on-screen, non-password Edit named `Address and search bar`, class `OmniboxViewViews`, owned by the same process as the browser's top-level `Chrome_WidgetWin_1` window, with the expected `LocationBarView` and `ToolbarView` ancestry and an executable basename of `chrome.exe`, `msedge.exe`, `brave.exe` or `chromium.exe`. A web-page input, another key, a shortcut, Firefox, an unreadable control or a forced Enter anywhere else stays manual. The address-bar exception is checked separately from the click rule, so the click danger-word list is not used for browsing.

The evidence readers and policy live in [`native_click.py`](ember_glass/native_click.py) and [`approval.py`](ember_glass/approval.py). Repeat and volume protection live in [`runner.py`](ember_glass/runner.py): Auto remembers the app-reported identity (role and accessible name) of each control it approved. **A repeat click on that control always comes back to you**, even if it moved, the window title changed or the model reworded the request. Identities are per task and cleared on the next task. At most **six** click gestures can be approved by Auto in one task; after that, further clicks need your OK. `double` and `double_click` count as one approval each, though Windows receives the double-click they requested. **At most one browser address-bar Enter can be approved per task.** A reload, retry, redirect or second destination returns to you for approval with an explanation. The address-bar budget is separate from the six-click budget.

Auto never approves typing, shortcuts, drags, payments, messages or destructive actions through its click callback. Its only keyboard exception is the verified, once-per-task address-bar Enter above. It never overrides built-in denials. It cannot make an unsafe action safe: a named low-risk-looking button can still change data, and an address can open a harmful page. Drive is a deliberate choice; Ask is the mode for reviewing each gated action. The UI says **Allow once** for a manual approval; the Auto badge appears only on a step this checkpoint and policy actually released. If the model repeats a control or needs another address-bar Enter, the card says why and waits for **Allow once** or **Not now**.

![Live Auto: the first address-bar Enter was approved automatically; the second was held for a person with the one-Enter budget explanation](docs/ember-glass-repeat-guard.png)

The earlier live click capture is kept as [`ember-glass-click-guard.png`](docs/ember-glass-click-guard.png): Auto approved the first real click on a harmless button and held the model's repeat for a person.

The earlier manual-approval capture from the live Ask run is also kept: [`ember-glass-approval.png`](docs/ember-glass-approval.png).

## Voice

Voice is **local and English-only**: Qt captures 16 kHz mono PCM from the current Windows default microphone and `faster-whisper` transcribes with the cached `base.en` model on this PC's CPU.

- Hold-to-talk uses the global Ctrl + Space key state without swallowing the shortcut. A tap shorter than 0.22 s is discarded. Recording stops automatically at a 95-second safety limit.
- Clicking the mic toggles click-to-talk; click again to transcribe and send.
- Release transcribes locally, then submits the text only if the runner is idle. If a task is already running, the transcript is left in the input and a message asks you to press Enter when ready.
- Only the resulting transcript is sent to the planner as task text. **Audio is not uploaded by Ember Glass.** The task text and screenshots still go to the configured planning model, just like typed tasks.
- Microphone audio needs a device that supports 16 kHz mono input (the default headset did here). If Whisper weights are not already cached, the first transcription downloads the model; the model is not checked into Git.

## What was verified

- **Real-model native GUI preview:** typed `Open Notepad and type hello` in the running Qt window using real OS pointer/keyboard input. Observed Working → Done in about 6.2 s over six displayed steps (looked at the screen, pressed Win, typed the dictated text, pressed Return, typed the text, checked the result). The final note is `Opened Notepad and typed hello.`, followed by the explicit caption `Preview summary — nothing was changed.` The native page had no console errors, the local Inter font loaded, and no input was injected in this dry run. Dry-run reports what the model planned and claims; it does not verify the desktop changed.
- **Real live Ask path:** the running GUI switched to Ask, started a real live task, and posted actual Windows keyboard input (Win, typed text). At each gated Return it showed the real approval card and paused. **Allow once** released that one action; a later **Not now** produced `press denied`, `Paused`, and zero further commands. The test did not complete the Notepad goal in the live session, so live task success is not claimed. No destructive action, payment or login was tested or authorized.
- **Real live Auto click path:** on an isolated Chrome window showing a harmless local test page, a real Drive + Auto task clicked one orange `Paint blue` button. Windows UI Automation identified the control and Auto approved the first click; the target's own counter changed from zero clicks/white to exactly **one click/blue**. When the planner tried the same control again, Ember withheld the Auto badge, named `Paint blue`, and explained that Auto had already clicked it. **Not now** ended the task as `Paused` with `click denied`; the target still had exactly one click and a blue canvas.
- **Real live Auto browser path, including foreground stealing and a real model completion:** using the default installed PySide6 Qt WebEngine window (not a browser front end), an isolated ordinary Chrome window held the harmless page `http://127.0.0.1:9456`. The address bar had real keyboard focus before Ember was brought forward with a real pointer click, the scenario that used to lose Chrome's internal caret. A typed live Drive + Auto request asked Ember to enter `127.0.0.1:9456` and press Enter. The real `deepseek-v4.1-flash` route returned three HTTP 200 responses. The task posted fourteen Unicode characters to the browser address bar; the next plain Return produced `native_control=address_bar` and was **approved automatically** (`auto approved browser address enter`, risk 0.0, number 1). The local server independently logged a new `GET /` at **22:09:21**, after the command was posted. The GUI reached **Done** with orange checks for Looked at the screen, Typed your text, Pressed Return **AUTO**, and Checked the result, showing `Model-reported result — check your desktop.` It also inspected the loaded local page; no application or target console errors were recorded. This is the capture at the top of this README.
- **Real browser budget check:** in a separate live run on the same code, the first address-bar Return was approved automatically with risk 0.0 and posted real Return key-down/up. The planner's second address-bar Enter was withheld even though Auto was on. The card said `Press Return in the browser address bar` and explained that Auto had already used its one address-bar Enter for the task; **Not now** produced `Paused` / `press denied` and no further command. The native capture is below. Earlier debug runs also confirmed an unverified or non-omnibox Return stays manual.
- **Native caret memory:** a real Chrome UIA probe started with a focused omnibox, moved focus out by a real pointer click, then restored it via `ForegroundTracker.restore()`; the live native omnibox proof became valid again. Eight isolated unit tests cover capture, bad or missing evidence, wrong window/process, failure, and clearing. This is best-effort focus restoration, not a promise every browser will restore a caret; the next Auto Enter is still allowed only if the live proof passes again.
- **Voice pipeline:** microphone capture with Qt was exercised on the local default device and a real local faster-whisper pass transcribed synthetic speech PCM correctly. A naturally spoken end-to-end push-to-talk sentence into a live task was **not** exercised. A real Ctrl + Space hold was captured and cancelled by local voice activity detection when only silence was present.
- **Regression suite:** `133` tests pass, and `ruff check clients/ember-glass` passes. They cover click and navigation policy and evidence boundaries, the one-Enter budget, focus/caret memory, repeat protection and the per-task click budget, pending approval futures, mode persistence, timeline/state behavior and speech worker handling without using the network or microphone.
- **Native layout:** idle, expanded settings, waiting/approval, paused and done cards were inspected in the real frameless Qt window. Settings expands the app from its idle content height to 540 CSS pixels and collapses back. At the expanded size the scroll container is exactly as tall as its content (538 CSS px client and scroll height), so the full Auto explanation including browser Enter, safety note, voice status and **Quit** are visible without scrolling.

![Native safety and voice settings](docs/ember-glass-settings.png)

The screenshots in this folder are captures of the native Qt content area. The done, settings and repeat-guard captures reflect the final browser-Enter safety copy and local Inter font. The click-guard capture documents the earlier real click check; the manual-approval capture predates the icon/font correction and bounded Auto changes and is retained only as evidence of the live Ask path.

## Architecture

```text
Qt frameless transparent window (app.py)
  └─ QWebEngineView renders ui/index.html (HTML/CSS/JS, local Inter font)
       ↕ QWebChannel `freefall` Bridge: state + commands
  EmberController (Qt GUI thread)
    ├─ VoiceController: QAudioSource → PCM → threaded local Whisper → transcript
    ├─ ForegroundTracker: remember the user's other window and verified browser caret; restore when Ember yields
    └─ EmberRunner: dedicated asyncio loop
         └─ real Freefall Brain, provider, decider, Capturer, SafetyGate, Executor
               └─ configured API endpoint + Windows send-input backend
```

- [`ember_glass/app.py`](ember_glass/app.py) owns the native window, global hotkey polling, tray menu and bridge. Before Ember comes forward for push-to-talk it remembers the other window and, only if already verified there, its browser address-bar caret; typed requests and completed/empty voice captures clear that memory.
- [`ember_glass/foreground.py`](ember_glass/foreground.py) restores the last usable other window Ember borrowed focus from. It never chooses a model target or launches an app. It rechecks the exact browser window and attempts native caret focus; failure is logged and the normal evidence check still decides whether Enter may proceed automatically.
- [`ember_glass/runner.py`](ember_glass/runner.py) loads the real Freefall provider/config each task and runs the real `Brain` with `dry_run` set from the chosen mode. It keeps all safety confirmations enabled and owns the confirm callback, pending Allow/Not now futures, click identities/repeat guard, six-click budget and separate one-Enter navigation budget. A dedicated thread keeps the UI responsive.
- [`ember_glass/approval.py`](ember_glass/approval.py) subclasses the real `SafetyGate` to review allowed clicks and forced plain Returns, and evaluates the narrow Auto policies. [`ember_glass/native_click.py`](ember_glass/native_click.py) independently reads the live Windows control inside a mapped click point or the currently focused native address bar via UI Automation. Missing evidence fails closed to a manual prompt.
- [`ember_glass/voice.py`](ember_glass/voice.py) owns microphone capture, local transcription and status.
- [`ember_glass/ui/index.html`](ember_glass/ui/index.html) is the polished Ember Glass surface and production-state styling.
- [`src/freefall/brain/loop.py`](../../src/freefall/brain/loop.py) has a small upstream-fork change: optional structured observer events for turns, actions and failures, so the timeline does not scrape terminal logs.
- API credentials are **not** stored in this client. It uses the existing Freefall config and environment. On this PC the configured OpenAI-compatible route is `deepseek-v4.1-flash` through the user's separate loopback OpenCode Go relay, which reads their existing OpenCode login. That relay lives outside the repository and is not distributed with the fork.

### Install / launch from this checkout

Requirements: Windows, Python 3.13, network access for first dependency/model download, and an already configured Freefall model route. From this folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

This creates `../../.venv-ember`, installs the Freefall package in editable mode plus the Qt and local Whisper dependencies, and creates the Start Menu shortcut. Add `-DesktopShortcut` for a desktop shortcut. The installer is idempotent when the environment already exists. `run-ember-glass.cmd` starts the installed environment; `python -B -m ember_glass.app --no-hotkeys` disables global push-to-talk for troubleshooting.

Run the tests from the repository root:

```powershell
.\.venv-ember\Scripts\python.exe -m pytest -q clients/ember-glass/tests
```

## Limits and next steps

This is a `0.1.0` development companion installed from the checkout, not a signed standalone installer or a finished consumer product. It currently assumes the local checkout/environment and an existing configured Freefall model route. There is no wake word, no spoken reply, no task history browser, and no automatic updater. Voice is push-to-talk/click-to-talk English only. Live planner reliability still depends on the upstream Freefall model, screenshot loop and Windows input backend. **Done in a live run means the model reported done, not that Ember independently verified the result.** Ember now shows `Model-reported result — check your desktop.` under a live completion to keep that distinction visible; a dry run instead shows `Preview summary — nothing was changed.` The planner can miss a target, claim success after a miss, or ask to repeat an action; Auto's scope check and repeat guard only decide whether *that approval prompt* may be answered automatically.

Auto's evidence rules are a conservative heuristic, not a guarantee that a control or destination is harmless: names can be misleading, a one-click change can matter, and a single Enter in the address bar can open a new page or trigger a site action. Auto does not decide that a website is safe or trustworthy. It depends on Windows UI Automation exposing the target and on the browser exposing its native omnibox; rendering engine, browser version, language/name changes and custom toolbars can prevent a match, in which case Enter waits for you. The live tests used isolated local pages, not YouTube or account actions; the unrelated earlier verification on an external site was not used as proof of successful navigation. Foreground restoration and native caret memory are best-effort, and if the live focused-control check fails the old behavior returns: the action waits for a manual OK. The client assumes the default microphone supports 16 kHz mono, and the natural spoken path still needs a person at the microphone. For broader distribution the next steps are a signed packaged installer, an in-app safe provider setup flow, and manual assistive-technology testing of the desktop UI.
