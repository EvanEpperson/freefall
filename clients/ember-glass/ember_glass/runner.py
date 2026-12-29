"""Background runner for the Ember Glass desktop app.

This is the real Freefall planner, screen reader, safety gate and Windows input
backend. Nothing here simulates actions: preview runs pass dry_run=True and live
runs use the same Executor as the terminal live runner.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("ember_glass.runner")
ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

# The approval layer imports the fork's own safety gate, so set up src first.
from .approval import EmberSafetyGate, click_target_identity, is_return_press, routine_click_allowed, routine_navigation_allowed  # noqa: E402

MODES = ("dry-run", "ask", "drive")
MAX_AUTO_CLICKS_PER_TASK = 6
# Navigation changes the active page. Auto may send one address-bar Enter per
# task; a reload, retry or second destination is the person's decision.
MAX_AUTO_BROWSER_ENTERS_PER_TASK = 1
# The planner reports these too, but they neither act on the desktop nor read
# its result. Keep bookkeeping and commentary out of the activity timeline.
_NON_ACTION_VERBS = frozenset({"wait", "task", "note", "say", "answer", "el_answer", "inspect"})
# These commands send keys/text to whichever window has focus. After a manual
# approval, do not release one unless the person's previous app is foreground.
_FOCUS_REQUIRED_VERBS = frozenset({"press", "hold", "release", "type", "paste", "el_type", "hotkey", "key", "keypress", "chord"})


@dataclass
class TaskSnapshot:
    phase: str = "idle"
    title: str = ""
    steps: list[dict[str, Any]] | None = None
    note: str = ""
    mode: str = "dry-run"
    auto: bool = True
    live: bool = False
    elapsed_ms: int = 0
    pending: dict[str, Any] | None = None
    error: str = ""
    result_status: str = ""


def friendly_step(raw: str) -> str:
    """Turn a Freefall command into a short, truthful UI label."""
    raw = raw.strip()
    parts = raw.split(None, 1)
    verb = parts[0].lower() if parts else ""
    rest = parts[1] if len(parts) > 1 else ""
    if verb == "done":
        return "Checked the result"
    if verb == "click":
        return "Clicked the screen" if rest and re.fullmatch(r"-?\d+\s+-?\d+", rest) else "Clicked a control"
    if verb in ("double", "double_click"):
        return "Double-clicked" if rest and re.fullmatch(r"-?\d+\s+-?\d+", rest) else "Double-clicked a control"
    if verb == "right_click":
        return "Right-clicked"
    if verb == "middle_click":
        return "Middle-clicked"
    if verb in ("el_press", "press_el"):
        return "Pressed a control"
    if verb == "press":
        key = rest.replace("+", " + ").strip()
        return ("Pressed " + key.title()) if key else "Pressed a key"
    if verb in ("type", "el_type", "paste"):
        return "Typed your text"
    if verb in ("key", "hotkey", "chord"):
        return "Used a keyboard shortcut"
    if verb == "scroll":
        return "Scrolled the view"
    if verb == "drag":
        return "Dragged across the screen"
    if verb == "move":
        return "Moved the pointer"
    if verb == "wait":
        return "Waited for the app"
    if verb == "say":
        return "Replied"
    if verb == "open":
        return "Opened a destination"
    if verb == "launch":
        return "Opened an app"
    if verb in ("hold", "release"):
        return "Used " + rest[:24] if rest else "Held a key"
    if verb in ("press", "focus"):
        return rest[:34] or "Focused a control"
    return (verb.replace("_", " ").title() + (": " + rest[:34] if rest else "")).strip()


def click_question(cmd: Any, verdict: Any, fallback: str, code: str) -> tuple[str, str]:
    """Show which named control is waiting, and why Auto did not release it."""
    if getattr(verdict, "ember_click_review", False):
        evidence = getattr(verdict, "ember_click_evidence", None) or ()
        targets = [t for t in evidence if isinstance(t, dict)]
        name = ""
        if targets:
            names = targets[-1].get("names")
            if isinstance(names, (list, tuple)) and names and isinstance(names[0], str):
                name = " ".join(names[0].split())[:60]
        if name:
            gesture = "Double-click" if cmd.verb in ("double", "double_click") else "Click"
            fallback = f'{gesture} "{name}"'
        if code == "repeat":
            return fallback, "Auto already clicked this control in this task. Allow another only if you mean to repeat it."
        if code == "budget":
            return fallback, f"Auto reached its limit of {MAX_AUTO_CLICKS_PER_TASK} clicks for this task. Review the next one yourself."
        if code == "unidentified":
            return fallback, "Auto could not confirm which control this is. Your OK is needed."
    return fallback, verdict.reason


def navigation_question(verdict: Any, fallback: str, code: str) -> tuple[str, str]:
    """Explain why an address-bar Enter is waiting for the person."""
    if code == "budget":
        return (
            "Press Return in the browser address bar",
            "Auto already used its one address-bar Enter for this task. Reloading or navigating again needs your OK.",
        )
    if code == "focus":
        return (
            "Press Return in the browser address bar",
            "Ember couldn’t bring your browser back to the front. Click it once, then try again.",
        )
    if code == "unverified":
        return (
            "Press Return in the browser address bar",
            "Auto could only OK Enter in Chrome or Edge’s focused address bar. This Return needs your OK.",
        )
    return fallback, verdict.reason


class EmberRunner:
    """Owns a dedicated asyncio loop; Qt talks to it through thread-safe calls."""

    def __init__(self, on_change: Callable[[], None], focus_target: Callable[[], bool] | None = None):
        self._on_change = on_change
        self._focus_target = focus_target
        self._lock = threading.RLock()
        self._mode = "dry-run"
        self._auto = True
        self._phase = "idle"
        self._title = ""
        self._note = ""
        self._steps: list[dict[str, Any]] = []
        self._started_mono: float | None = None
        self._elapsed_ms = 0
        self._error = ""
        self._result_status = ""
        self._pending: dict[str, Any] | None = None
        self._confirm_entries: dict[str, tuple[asyncio.Future, Any, Any]] = {}
        self._auto_click_targets: set[Any] = set()
        self._auto_click_count = 0
        self._auto_enter_count = 0
        self._task: asyncio.Task | None = None
        self._brain: Any = None
        self._killswitch: Any = None
        self._cg: list[Any] = []  # dynamic confirm records
        self._future: Any = None
        self._closing = False
        self._log_tail: list[str] = []
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop_thread, name="EmberGlassBrain", daemon=True)
        self._thread.start()

    # --------------------------------------------------------------- lifecycle
    def _loop_thread(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def submit(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def close(self) -> None:
        self._closing = True
        self.stop()
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
        except RuntimeError:
            pass
        self._thread.join(timeout=2)

    def _changed(self) -> None:
        try:
            self._on_change()
        except Exception:
            log.exception("state listener failed")

    def _set(self, **changes: Any) -> None:
        with self._lock:
            for k, v in changes.items():
                # These are snapshots of private runner fields (mode -> _mode).
                # Setting a bare public attribute here would silently do nothing.
                setattr(self, "_" + k, v)
        self._changed()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            running = self._phase in ("working", "waiting")
            elapsed = self._elapsed_ms
            if running and self._started_mono is not None:
                elapsed = max(elapsed, int((time.monotonic() - self._started_mono) * 1000))
            snap = TaskSnapshot(
                phase=self._phase, title=self._title, steps=[dict(s) for s in self._steps],
                note=self._note, mode=self._mode, auto=self._auto, live=self._mode != "dry-run",
                elapsed_ms=elapsed, pending=dict(self._pending) if self._pending else None,
                error=self._error, result_status=self._result_status,
            )
        return snap.__dict__

    @property
    def busy(self) -> bool:
        return self._phase in ("working", "waiting")

    def set_mode(self, mode: str) -> bool:
        if mode not in MODES:
            return False
        if self.busy:
            self._flash_note("Finish or stop the current task before changing mode.")
            return False
        self._set(mode=mode, note="" if self._phase == "idle" else self._note)
        return True

    def set_auto(self, enabled: bool) -> None:
        self._auto = bool(enabled)
        self._changed()
        try:
            self._loop.call_soon_threadsafe(self._auto_release_pending)
        except RuntimeError:
            pass

    def _flash_note(self, text: str) -> None:
        with self._lock:
            self._note = text
        self._changed()

    # ----------------------------------------------------------------- one task
    def _claim_auto_click(self, cmd: Any, verdict: Any) -> str:
        """Allow one Auto click and return its code, or why it abstained.

        Only called on the asyncio loop. A control Auto already clicked in this
        task, and any click past the small task budget, goes back to the person
        even when the basic policy looks routine.
        """
        if not routine_click_allowed(cmd, verdict, auto=self._auto, mode=self._mode):
            return "" if getattr(verdict, "ember_click_review", False) else "policy"
        identity = click_target_identity(verdict)
        if identity is None:
            return "unidentified"
        if identity in self._auto_click_targets:
            return "repeat"
        if self._auto_click_count >= MAX_AUTO_CLICKS_PER_TASK:
            return "budget"
        self._auto_click_targets.add(identity)
        self._auto_click_count += 1
        verdict.ember_auto = True
        log.info(
            "auto approved routine click verb=%s risk=%s number=%s",
            cmd.verb, getattr(verdict, "risk", None), self._auto_click_count,
        )
        return "approved"

    def _restore_focus_for_input(self) -> bool:
        """Bring back the person's previous app before posting keys or text."""
        callback = self._focus_target
        if callback is None:
            return True  # isolated unit test without a desktop
        try:
            return bool(callback())
        except Exception:
            log.exception("could not restore input focus")
            return False

    def _claim_auto_navigation(self, cmd: Any, verdict: Any) -> str:
        """Auto answers one address-bar Enter per task, only with native omnibox proof."""
        plain_return = is_return_press(cmd)
        if plain_return and self._mode == "drive" and self._auto:
            # Once Auto has navigated, never approve another plain Return in this
            # task, even when the address bar is no longer the focused control.
            if self._auto_enter_count >= MAX_AUTO_BROWSER_ENTERS_PER_TASK:
                log.info("auto withheld browser return: navigation budget reached")
                return "budget"
        evidence = getattr(verdict, "ember_navigation_evidence", None)
        if not routine_navigation_allowed(cmd, verdict, evidence, auto=self._auto, mode=self._mode):
            return "unverified" if plain_return and evidence is None else "policy"
        if not self._restore_focus_for_input():
            log.info("auto withheld browser return: previous window is not in foreground")
            return "focus"
        self._auto_enter_count += 1
        verdict.ember_auto = True
        log.info("auto approved browser address enter risk=%s browser=%s number=%s", getattr(verdict, "risk", None), evidence.get("browser"), self._auto_enter_count)
        return "approved"

    def start(self, text: str) -> bool:
        text = " ".join((text or "").split())
        if not text:
            return False
        if self.busy:
            return False
        with self._lock:
            if self._phase in ("working", "waiting"):
                return False
            self._phase = "working"
            self._title = text if len(text) <= 44 else text[:43].rstrip() + "…"
            self._note = ""
            self._error = ""
            self._result_status = ""
            self._steps = [{"label": "Understanding your request", "status": "active", "meta": "thinking", "auto": False}]
            self._started_mono = time.monotonic()
            self._elapsed_ms = 0
            self._pending = None
            self._confirm_entries.clear()
            self._auto_click_targets.clear()
            self._auto_click_count = 0
            self._auto_enter_count = 0
        self._changed()
        self._future = self.submit(self._run(text))
        return True

    def _printer(self, msg: str) -> None:
        """Keep the planner's scrubbed diagnostic lines for troubleshooting."""
        try:
            line = str(msg).rstrip()
            with self._lock:
                self._log_tail.append(line)
                if len(self._log_tail) > 160:
                    del self._log_tail[:-120]
            log.info("brain: %s", line)
        except Exception:
            log.exception("progress callback failed")

    def _without_thinking(self) -> None:
        self._steps = [s for s in self._steps if not (s["status"] == "active" and s["meta"] in ("thinking", "working"))]

    def _observe(self, event: dict[str, Any]) -> None:
        """Translate the planner's structured observer events into a short,
        truthful activity timeline. Raw logs stay in the rotating app log."""
        try:
            kind = event.get("type")
            with self._lock:
                if self._phase != "working":
                    return
                changed = False
                if kind == "turn":
                    self._without_thinking()
                    if not any(s.get("meta") == "seen" for s in self._steps):
                        self._steps.insert(0, {"label": "Looked at the screen", "status": "done", "meta": "seen", "auto": False})
                    self._steps.append({"label": "Thinking about the next step", "status": "active", "meta": "thinking", "auto": False})
                    self._steps = self._steps[-7:]
                    changed = True
                elif kind == "action":
                    verb = str(event.get("verb") or "")
                    raw = str(event.get("raw") or "")
                    if verb in _NON_ACTION_VERBS:
                        return
                    self._without_thinking()
                    label = "Checked the result" if verb == "done" else friendly_step(raw)
                    if verb == "done":
                        self._steps.append({"label": label, "status": "active", "meta": "working", "auto": False})
                    else:
                        denied = event.get("action") == "deny"
                        self._steps.append({
                            "label": label,
                            "status": "failed" if denied else "done",
                            "meta": "declined" if denied else "done",
                            "auto": (not denied) and bool(event.get("auto")),
                        })
                    self._steps = self._steps[-7:]
                    changed = True
                if changed:
                    self._changed()
        except Exception:
            log.exception("could not render progress event")

    async def _run(self, text: str) -> None:
        from freefall import __version__
        from freefall.act.backend import make_input_backend
        from freefall.act.executor import Executor
        from freefall.brain import Brain, BrainConfig
        from freefall.capture.backends import make_backend
        from freefall.capture.capturer import Capturer
        from freefall.capture.displays import pick_display
        from freefall.capture.gate import ChangeGate
        from freefall.capture.ring import FrameRing
        from freefall.clock import SessionClock
        from freefall.decide import get_decider
        from freefall.providers import get_provider
        from freefall.providers._http import aclose_all
        from freefall.safety import KillSwitch
        from freefall.safety.gate import describe_command
        from freefall.tasks import TaskStore
        from freefall.telemetry import Telemetry
        from freefall.config import load_config, read_back_flags

        cfg = load_config()
        mode = self._mode
        live = mode != "dry-run"
        clock = SessionClock()
        tele = None
        tasks = None
        capturer = None
        executor = None
        provider = None
        try:
            provider = get_provider(cfg.provider, cfg)
            try:
                decider = get_decider(cfg.decider, cfg)
            except Exception:
                # A missing hosted risk-key is handled as local by the CLI. Our
                # configured local decider is always available.
                decider = get_decider("local", cfg)
            ks = KillSwitch()
            self._killswitch = ks
            backend = make_input_backend(live)
            executor = Executor(backend, clock, ks, live=live)
            display = pick_display(cfg.display)
            cap_backend = make_backend("auto", cfg.exclude_bundle_ids)
            ring = FrameRing(cfg.ring_size)
            loop = asyncio.get_running_loop()

            def capture_lost() -> None:
                ks.trigger("screen capture failed")
                loop.call_soon_threadsafe(executor.release_all)

            capturer = Capturer(
                cap_backend, display, clock, ring, fps=cfg.fps, max_edge=cfg.max_edge,
                jpeg_quality=cfg.jpeg_quality, gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s),
                on_capture_lost=capture_lost,
            )
            capturer.start()
            log.info("task started version=%s live=%s provider=%s input=%s capture=%s", __version__, live, cfg.provider, getattr(backend, "name", type(backend).__name__), display)

            async def confirm(cmd: Any, verdict: Any) -> bool:
                # The real gate has already run its rules and risk scoring. This
                # callback sees its own confirmations and Ember's click checkpoints.
                described = describe_command(cmd)
                evidence = getattr(verdict, "ember_click_evidence", None) or ()
                log.info("click checkpoint verb=%s risk=%s review=%s auto=%s targets=%s", cmd.verb, getattr(verdict, "risk", None), getattr(verdict, "ember_click_review", False), self._auto, len(evidence))
                decision = self._claim_auto_click(cmd, verdict)
                if decision == "approved":
                    return True
                nav_decision = self._claim_auto_navigation(cmd, verdict)
                if nav_decision == "approved":
                    return True
                if nav_decision in ("budget", "focus", "unverified") and is_return_press(cmd):
                    summary, reason = navigation_question(verdict, described, nav_decision)
                else:
                    summary, reason = click_question(cmd, verdict, described, decision)
                if decision in ("repeat", "budget", "unidentified"):
                    log.info("auto withheld code=%s verb=%s approved_so_far=%s", decision, cmd.verb, self._auto_click_count)
                cid = uuid.uuid4().hex[:10]
                fut = loop.create_future()
                self._confirm_entries[cid] = (fut, cmd, verdict)
                with self._lock:
                    self._without_thinking()
                    self._steps.append({"label": friendly_step(cmd.raw), "status": "active", "meta": "working", "auto": False})
                    self._steps = self._steps[-7:]
                    self._pending = {"id": cid, "summary": summary, "reason": reason}
                    self._phase = "waiting"
                    self._note = ""
                self._changed()
                log.info("asking user confirm verb=%s risk=%s force=%s into=%r", cmd.verb, getattr(verdict, "risk", None), getattr(verdict, "force", False), getattr(verdict, "into", ""))
                allowed = False
                try:
                    allowed = await fut
                finally:
                    self._confirm_entries.pop(cid, None)
                    with self._lock:
                        if self._pending and self._pending.get("id") == cid:
                            self._pending = None
                        if self._phase == "waiting":
                            self._phase = "working"
                    self._changed()
                    log.info("user answer=%s verb=%s", "allow" if allowed else "deny", cmd.verb)
                return bool(allowed)

            gate = EmberSafetyGate(
                decider, threshold=cfg.risk_threshold, timeout_s=cfg.risk_timeout_s,
                mode=cfg.risk_check, confirm=confirm, live=live, confirmations=True,
                fast_path=cfg.risk_fast_path, profile=cfg.gate_profile,
            )
            # Telemetry stores normal Freefall JSONL runs and task ids. Keep it
            # under the user's Freefall data dir like the CLI.
            try:
                tele = Telemetry(cfg.runs_dir, clock)
                tasks = TaskStore(Path(cfg.data_dir) / "tasks.sqlite", session=tele.session_id)
            except Exception:
                log.exception("telemetry/task store unavailable; continuing with memory only")
                tele, tasks = None, None
            read_back = read_back_flags(cfg, None)
            brain = Brain(
                provider=provider, decider=decider, ring=ring, executor=executor, gate=gate, clock=clock,
                telemetry=tele, tasks=tasks, killswitch=ks, printer=self._printer, observer=self._observe,
                cursor=None,
                config=BrainConfig(
                    max_turns=cfg.turns_for("drive" if live else "dry-run"), max_seconds=cfg.max_seconds,
                    max_tokens=cfg.max_tokens, frames_per_turn=cfg.frames_per_turn,
                    app_response_timeout_s=cfg.app_response_timeout_s, coordinate_space=cfg.coordinate_space,
                    language=cfg.stt_language, dry_run=not live, show_events=True, named_press=cfg.named_press,
                    read_back=read_back[0], read_back_stop_on_change=read_back[1],
                ),
            )
            self._brain = brain
            register_task = None

            def register() -> None:
                nonlocal register_task
                if tasks is not None and tele is not None:
                    try:
                        register_task = tasks.add(text, activate=True)
                        brain.note_task_id = register_task.id
                    except Exception:
                        log.exception("could not record task")

            brain.typed_task = True
            result = await brain.run(text, under_lock=register)
            status = str(result.status)
            summary = result.summary or ""
            error = result.error or ""
            ok = status == "done" or (not live and status == "unverified")
            if ok and tasks is not None and register_task is not None:
                try:
                    rec = tasks.get(register_task.id)
                    if rec and rec.status != "done":
                        tasks.done(register_task.id)
                except Exception:
                    log.exception("could not mark task done")
            with self._lock:
                now = time.monotonic()
                if self._started_mono is not None:
                    self._elapsed_ms = int((now - self._started_mono) * 1000)
                self._result_status = status
                self._pending = None
                if ok:
                    self._phase = "done"
                    # Settle the activity in progress. An earlier declined
                    # step stays declined rather than being rewritten.
                    self._without_thinking()
                    for s in self._steps:
                        if s["status"] == "active":
                            s["status"] = "done"
                            s["meta"] = "done"
                    # Always finish on the verification command when present.
                    if not self._steps or self._steps[-1]["label"] != "Checked the result":
                        self._steps.append({"label": "Checked the result", "status": "done", "meta": "done", "auto": False})
                    self._steps = self._steps[-8:]
                    self._note = summary or ("Preview complete — nothing was clicked or typed." if not live else "Done.")
                    log.info("task done status=%s live=%s turns=%s commands=%s summary=%s", status, live, result.turns, result.commands, summary)
                elif status in ("stopped", "cancelled", "cancelled_by_user"):
                    self._phase = "paused"
                    self._without_thinking()
                    for s in self._steps:
                        if s["status"] == "active":
                            s["status"] = "pending"
                            s["meta"] = "stopped"
                    self._note = summary or "Stopped. Nothing more will run."
                    log.info("task stopped status=%s", status)
                else:
                    self._phase = "error"
                    for s in self._steps:
                        if s["status"] == "active":
                            if s["meta"] == "thinking":
                                s["label"] = "Could not finish the request"
                            s["status"] = "failed"
                            s["meta"] = "failed"
                    self._note = error or summary or status.replace("_", " ").capitalize()
                    self._error = error or status
                    log.warning("task ended status=%s error=%s summary=%s", status, error, summary)
            self._changed()
        except Exception as exc:
            log.exception("runner failed")
            with self._lock:
                self._phase = "error"
                self._error = f"{type(exc).__name__}: {exc}"
                self._note = "The task could not continue. " + self._error
                for s in self._steps:
                    if s["status"] == "active":
                        s["status"] = "failed"
            self._changed()
        finally:
            self._brain = None
            self._killswitch = None
            if executor is not None:
                try:
                    executor.release_all()
                except Exception:
                    pass
            if capturer is not None:
                try:
                    capturer.stop()
                except Exception:
                    pass
            try:
                await aclose_all()
            except Exception:
                pass
            if tele is not None:
                try:
                    tele.close()
                except Exception:
                    pass
            if tasks is not None:
                try:
                    tasks.close()
                except Exception:
                    pass
            if not self._closing:
                with self._lock:
                    if self._phase in ("working", "waiting"):
                        self._phase = "paused" if self._killswitch is None else self._phase
                self._changed()

    # ----------------------------------------------------------- control actions
    def reset(self) -> None:
        """Dismiss a finished, failed or stopped task so the card returns to idle."""
        if self.busy:
            return
        with self._lock:
            self._phase = "idle"
            self._title = ""
            self._note = ""
            self._steps = []
            self._error = ""
            self._result_status = ""
            self._pending = None
            self._elapsed_ms = 0
            self._started_mono = None
        self._changed()

    def stop(self) -> None:
        if not self.busy:
            return
        try:
            self._loop.call_soon_threadsafe(self._stop_on_loop)
        except RuntimeError:
            pass

    def _stop_on_loop(self) -> None:
        ks = self._killswitch
        if ks is not None:
            try:
                ks.trigger("stopped in Ember Glass")
            except Exception:
                log.exception("kill switch failed")
        brain = self._brain
        if brain is not None:
            try:
                brain.interrupt("stopped in Ember Glass")
            except Exception:
                log.exception("brain interrupt failed")
        for fut, _cmd, _v in list(self._confirm_entries.values()):
            if not fut.done():
                fut.set_result(False)

    def resolve_confirm(self, cid: str, allow: bool) -> None:
        try:
            self._loop.call_soon_threadsafe(self._resolve_on_loop, cid, bool(allow))
        except RuntimeError:
            pass

    def _resolve_on_loop(self, cid: str, allow: bool) -> None:
        entry = self._confirm_entries.get(cid)
        if not entry:
            return
        fut, cmd, _v = entry
        if not fut.done():
            if allow and getattr(cmd, "verb", "") in _FOCUS_REQUIRED_VERBS and not self._restore_focus_for_input():
                # Never send the person's approved keystrokes into Ember itself.
                log.warning("approved input withheld: previous window could not be restored verb=%s", cmd.verb)
                allow = False
            fut.set_result(allow)

    def _auto_release_pending(self) -> None:
        if not self._auto or self._mode != "drive":
            return
        for _cid, (fut, cmd, verdict) in list(self._confirm_entries.items()):
            if fut.done():
                continue
            if routine_click_allowed(cmd, verdict, auto=True, mode="drive"):
                outcome = self._claim_auto_click(cmd, verdict)
                if outcome != "approved":
                    log.info("auto withheld waiting click code=%s", outcome)
                    continue
                log.info("auto released waiting routine click number=%s", self._auto_click_count)
                fut.set_result(True)
                break
