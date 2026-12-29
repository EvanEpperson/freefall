# Freefall · Ember Glass

A small Windows desktop companion for Freefall, built in the Ember Glass direction. It is a real front end for Freefall's planner, screen awareness, safety gate and input executor — not a mockup.

![Ember Glass after a real-model dry run](docs/ember-glass-done.png)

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
| **Drive** | Real Windows input. With Auto on (the default), Auto may answer *yes* to the first low-risk click on a named control, up to six automatically approved clicks per task. Repeats and everything else follow Freefall's safety gate; with Auto off, every gated prompt waits for you. Prefer Ask when you want to review each gated action. |

### What Auto can approve — and what it cannot

Auto is deliberately narrower than a blanket `--yes` flag. It answers only Ember Glass's own live **click checkpoint**, and only in **Drive** with **Auto on**. Freefall's real safety gate scores the action and keeps its built-in allow/deny rules. Ember wraps clicks the gate already allowed into a reviewable confirmation, then Auto may release an ordinary `click`, `double`, or `double_click` only when all of these hold:

- the gate did not force the confirmation or deny the click;
- the gate's explicit numeric risk is finite and strictly below **0.35** (missing, NaN, bool and higher scores never qualify);
- the gate supplied a non-empty reason and the review came from Ember's checkpoint, not a question the upstream gate chose to ask;
- Windows UI Automation confirms that the live click point is inside a visible, enabled, named control with a routine role such as button, hyperlink, menu item, tab, split button or editable field. The check resolves the point through the app's selected display, rejects coordinates outside the captured frame, and ignores anything owned by Ember Glass itself; and
- every reported target name, window context and the raw resolved action avoids the conservative danger words in `DANGEROUS_TARGET` (for example pay, send, delete, publish, login, password, checkout, confirm, reset, run). Missing, malformed, offscreen or ambiguous evidence means **ask the person**, never auto-allow.

The first layer lives in [`approval.py`](ember_glass/approval.py) and uses the UI Automation reader in [`native_click.py`](ember_glass/native_click.py). The second layer is repeat and volume protection in [`runner.py`](ember_glass/runner.py): Auto remembers the app-reported identity (role and accessible name) of each control it approved. **A repeat click on that control always comes back to you**, even if it moved, the window title changed or the model reworded the request. Identities are per task and cleared on the next task. At most **six** click gestures can be approved by Auto in one task; after that, further clicks need your OK. `double` and `double_click` count as one approval each, though Windows receives the double-click they requested.

Auto never approves typing, Return, shortcuts, drags, payments, messages or destructive actions through this callback, and it never overrides built-in denials. It cannot make an unsafe action safe: a named low-risk-looking button can still change data, so Drive is a deliberate choice. The UI says **Allow once** for a manual approval; the Auto badge appears only on a step this checkpoint and policy actually released. If the model tries the same control again, the card says so and waits for **Allow once** or **Not now**.

![Live Auto real desktops: the first click was approved automatically; the repeat was held for a person](docs/ember-glass-repeat-guard.png)

The earlier manual-approval capture from the live Ask run is also kept: [`ember-glass-approval.png`](docs/ember-glass-approval.png).

## Voice

Voice is **local and English-only**: Qt captures 16 kHz mono PCM from the current Windows default microphone and `faster-whisper` transcribes with the cached `base.en` model on this PC's CPU.

- Hold-to-talk uses the global Ctrl + Space key state without swallowing the shortcut. A tap shorter than 0.22 s is discarded. Recording stops automatically at a 95-second safety limit.
- Clicking the mic toggles click-to-talk; click again to transcribe and send.
- Release transcribes locally, then submits the text only if the runner is idle. If a task is already running, the transcript is left in the input and a message asks you to press Enter when ready.
- Only the resulting transcript is sent to the planner as task text. **Audio is not uploaded by Ember Glass.** The task text and screenshots still go to the configured planning model, just like typed tasks.
- Microphone audio needs a device that supports 16 kHz mono input (the default headset did here). If Whisper weights are not already cached, the first transcription downloads the model; the model is not checked into Git.

## What was verified

- **Real-model native GUI preview:** typed `Open Notepad and type hello` in the running Qt window with actual pointer/keyboard input. Observed Working → Done in about 6.2 s over six displayed steps (looked at the screen, pressed Win, typed the dictated text, pressed Return, typed the text, checked the result). The final note is `Opened Notepad and typed hello.`, followed by the explicit caption `Preview summary — nothing was changed.` The native page had no console errors, the local Inter font loaded, and no input was injected in this dry run. Dry-run reports what the model planned and claims; it does not verify the desktop changed.
- **Real live Ask path:** the running GUI switched to Ask, started a real live task, and posted actual Windows keyboard input (Win, typed text). At each gated Return it showed the real approval card and paused. **Allow once** released that one action; a later **Not now** produced `press denied`, `Paused`, and zero further commands. The test did not complete the Notepad goal in the live session, so live task success is not claimed. No destructive action, payment or login was tested or authorized.
- **Real live Auto path with repeat guard:** on an isolated Chrome window showing a harmless local test page, a real Drive + Auto task clicked one orange `Paint blue` button. The model's first click at about 2.7 s was identified through Windows UI Automation and approved by Auto; the target's own counter changed from zero clicks/white to exactly **one click/blue**. The planner then tried the *same* control again. At about 9.2 s Ember showed `Waiting for you` instead of a second Auto badge, named the control `Paint blue`, and explained that Auto had already clicked it. Choosing **Not now** ended the task as `Paused` with `click denied`; the target still reported exactly one click and a blue canvas. This verifies both automatic release of one evidenced click and a manual stop before repeating it. The guarded path was deliberately ended at the repeat prompt, so it is not claimed as a completed live goal.
- **Voice pipeline:** microphone capture with Qt was exercised on the local default device and a real local faster-whisper pass transcribed synthetic speech PCM correctly. A naturally spoken end-to-end push-to-talk sentence into a live task was **not** exercised.
- **Regression suite:** `95` runner/voice tests pass. They cover Auto policy and evidence boundaries, repeat protection and the per-task budget, pending approval futures, mode persistence, timeline/state behavior and speech worker handling without using the network or microphone.
- **Native layout:** idle, expanded settings, waiting/approval, paused and done cards were inspected in the real frameless Qt window. Settings expands the app from its idle content height to 540 CSS pixels and collapses back. At the expanded size the scroll container is exactly as tall as its content (538 CSS px client and scroll height), so the full Auto explanation, safety note, voice status and **Quit** are visible without scrolling.

![Native safety and voice settings](docs/ember-glass-settings.png)

The screenshots in this folder are captures of the native Qt window. The final preview, settings and repeat-guard captures load the local Inter font and reflect the final safety copy. The older manual-approval capture predates the icon/font resource correction and bounded Auto changes; it is retained only as evidence of the live Ask path.

## Architecture

```text
Qt frameless transparent window (app.py)
  └─ QWebEngineView renders ui/index.html (HTML/CSS/JS, local Inter font)
       ↕ QWebChannel `freefall` Bridge: state + commands
  EmberController (Qt GUI thread)
    ├─ VoiceController: QAudioSource → PCM → threaded local Whisper → transcript
    └─ EmberRunner: dedicated asyncio loop
         └─ real Freefall Brain, provider, decider, Capturer, SafetyGate, Executor
              └─ configured API endpoint + Windows send-input backend
```

- [`ember_glass/app.py`](ember_glass/app.py) owns the native window, global hotkey polling, tray menu and bridge.
- [`ember_glass/runner.py`](ember_glass/runner.py) loads the real Freefall provider/config each task and runs the real `Brain` with `dry_run` set from the chosen mode. It keeps all safety confirmations enabled and owns the confirm callback, pending Allow/Not now futures, repeat identities and six-click task budget. A dedicated thread keeps the UI responsive.
- [`ember_glass/approval.py`](ember_glass/approval.py) subclasses the real `SafetyGate` to add and evaluate the click checkpoint; [`ember_glass/native_click.py`](ember_glass/native_click.py) independently reads the live Windows control inside the click point via UI Automation. This evidence reader runs only for a live click the upstream gate already allowed.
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

Auto's evidence rules are a conservative heuristic, not a guarantee that a control is harmless: names can be misleading and even a one-click change can matter. They also depend on Windows UI Automation exposing the target; Electron/Chrome, native Win32/UWP and custom-rendered apps vary, and an unreadable target always falls back to manual approval. The live Auto check was exercised on a harmless local page, not across every Windows application. The client assumes the default microphone supports 16 kHz mono, and the natural spoken path still needs a person at the microphone. For broader distribution the next steps are a signed packaged installer, an in-app safe provider setup flow, and manual assistive-technology testing of the desktop UI.
