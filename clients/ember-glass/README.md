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
| **Drive** | Real Windows input. With Auto on (the default), Auto may answer *yes* to a narrow class of approval prompts; with Auto off, every prompt waits for you. Prefer Ask when you want to review each gated action. |

### What Auto can approve — and what it cannot

Auto is deliberately narrower than a blanket `--yes` flag. In **Drive**, with **Auto on**, it can approve only Freefall's `confirm` prompt for an ordinary `click`, `double`, or `double_click` when all of the following hold:

- the gate did not mark the verdict as forced;
- it supplied an explicit, finite numeric risk strictly below **0.35** (missing/NaN/boolean scores never qualify);
- it supplied a non-empty reason; and
- the raw click and resolved target contain none of the conservative danger words in `DANGEROUS_TARGET` (for example pay, send, delete, publish, sign in, password, checkout, confirm, run).

Those conditions are implemented in [`routine_click_allowed`](ember_glass/runner.py) and covered by boundary tests. Auto never approves typing, Return, shortcuts, drags, payments, messages or destructive actions through this callback. It also does not override built-in denials. It cannot make an unsafe action safe: an ordinary-looking click can still change data, so Drive is a deliberate choice. The UI says **Allow once** for a manual approval, and the Auto badge only appears on a step the gate classified as routine and this policy actually released.

![Live Ask run paused at a real approval](docs/ember-glass-approval.png)

## Voice

Voice is **local and English-only**: Qt captures 16 kHz mono PCM from the current Windows default microphone and `faster-whisper` transcribes with the cached `base.en` model on this PC's CPU.

- Hold-to-talk uses the global Ctrl + Space key state without swallowing the shortcut. A tap shorter than 0.22 s is discarded. Recording stops automatically at a 95-second safety limit.
- Clicking the mic toggles click-to-talk; click again to transcribe and send.
- Release transcribes locally, then submits the text only if the runner is idle. If a task is already running, the transcript is left in the input and a message asks you to press Enter when ready.
- Only the resulting transcript is sent to the planner as task text. **Audio is not uploaded by Ember Glass.** The task text and screenshots still go to the configured planning model, just like typed tasks.
- Microphone audio needs a device that supports 16 kHz mono input (the default headset did here). If Whisper weights are not already cached, the first transcription downloads the model; the model is not checked into Git.

## What was verified

- **Real-model native GUI dry run:** typed `Open Notepad and type hello` in the running Qt window using a real click and Enter, observed Working → Done in about 7.7 s, six truthful steps (looked at screen, pressed Win + R, typed text, pressed Return, typed text, checked result), final note `Opened Notepad and typed hello`, **zero native page/resource errors**. No input was injected in that dry run.
- **Real live Ask path:** the running GUI switched to Ask, started a real live task, and posted actual Windows keyboard input (Win, typed text). At each gated Return it showed the real approval card and paused. **Allow once** released that one action; a later **Not now** produced `press denied`, `Paused`, and zero further commands. The test did not complete the Notepad goal in the live session, so live task success is not claimed. No destructive action, payment or login was tested or authorized.
- **Voice pipeline:** microphone capture with Qt was exercised on the local default device and a real local faster-whisper pass transcribed synthetic speech PCM correctly. A naturally spoken end-to-end push-to-talk sentence into a live task was **not** exercised.
- **Regression suite:** `62` runner/voice tests pass; they cover Auto policy boundaries, mode persistence, timeline/state behavior, speech worker handling and confirmation futures without using the network or microphone.
- **Native layout:** idle, settings, waiting/approval, paused and done cards were inspected in the real frameless Qt window. Settings expands the small window from 400 to 478 CSS pixels of app height and collapses back, so all controls including Quit are visible without scrolling.

![Native safety and voice settings](docs/ember-glass-settings.png)

The screenshots in this folder are captures of the native Qt window. The approval capture predates the final icon/font resource correction; the final dry-run and settings captures load the local Inter font.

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
- [`ember_glass/runner.py`](ember_glass/runner.py) loads the real Freefall provider/config each task and runs the real `Brain` with `dry_run` set from the chosen mode. It keeps all safety confirmations enabled. A dedicated thread keeps the UI responsive.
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

This is a `0.1.0` development companion installed from the checkout, not a signed standalone installer or a finished consumer product. It currently assumes the local checkout/environment and an existing configured Freefall model route. There is no wake word, no spoken reply, no task history browser, and no automatic updater. Voice is push-to-talk/click-to-talk English only. Live planner reliability still depends on the upstream Freefall model, screenshot loop and Windows input backend. For broader distribution the next steps are a signed packaged installer, an in-app safe provider setup flow, and manual assistive-technology testing of the desktop UI.
