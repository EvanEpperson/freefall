"""Regression tests for Ember Glass approvals and timeline state."""
from __future__ import annotations

import asyncio
import math
from types import SimpleNamespace

import pytest

from ember_glass.runner import EmberRunner, friendly_step, routine_click_allowed


def click(**overrides):
    values = dict(verb="click", raw="click 812 420")
    values.update(overrides)
    return SimpleNamespace(**values)


def verdict(**overrides):
    values = dict(action="confirm", force=False, risk=0.12, reason="low-risk pointer action", into="Untitled - Notepad")
    values.update(overrides)
    return SimpleNamespace(**values)


def allowed(cmd=None, v=None, **options):
    options.setdefault("auto", True)
    options.setdefault("mode", "drive")
    return routine_click_allowed(cmd or click(), v or verdict(), **options)


@pytest.mark.parametrize("verb", ["click", "double", "double_click"])
def test_drive_auto_allows_low_risk_pointer_click(verb):
    assert allowed(click(verb=verb))


def test_approval_requires_auto_drive_and_a_confirmation_request():
    assert not allowed(auto=False)
    assert not allowed(mode="ask")
    assert not allowed(mode="dry-run")
    assert not allowed(mode="unknown")
    assert not allowed(v=verdict(action="allow"))
    assert not allowed(v=verdict(action="deny"))
    # Turning Auto on must never release a click that was not a routine confirmation.
    assert not allowed(v=verdict(action="allow"), auto=True)


@pytest.mark.parametrize("verb", ["type", "paste", "press", "hotkey", "drag", "scroll", "right_click", "el_press", "run", "done", ""])
def test_non_routine_verbs_are_never_auto_approved(verb):
    assert not allowed(click(verb=verb))


@pytest.mark.parametrize("risk", [None, "0.1", True, False, -0.001, 0.35, 0.6, 1.0, math.nan, math.inf, -math.inf])
def test_missing_or_unsafe_risk_never_passes(risk):
    assert not allowed(v=verdict(risk=risk))


@pytest.mark.parametrize("risk", [0, 0.0, 0.12, 0.349])
def test_low_numeric_risk_boundary(risk):
    assert allowed(v=verdict(risk=risk))


def test_forced_or_unexplained_confirmation_stays_with_the_person():
    assert not allowed(v=verdict(force=True, risk=0.0))
    assert not allowed(v=verdict(reason=""))
    assert not allowed(v=verdict(reason="   "))
    assert not allowed(v=verdict(reason=None))


@pytest.mark.parametrize("word", ["pay", "Pay", "purchase", "checkout", "Send", "Delete", "submit", "continue", "Sign in", "password", "install", "RESET"])
def test_dangerous_words_in_target_prevent_auto_approval(word):
    assert not allowed(click(raw="click 100 200"), verdict(into="Invoice — " + word))
    assert not allowed(click(raw="click " + word + " 100 200"))


def test_commerce_context_in_a_window_title_stays_with_the_person():
    assert not allowed(v=verdict(into="Notes - Checkout planning"))
    assert not allowed(v=verdict(into="Checkout - pay now"))
    assert not allowed(v=verdict(into="Notes - Check status"))
    # A legitimate notes window and an explanatory reason still pass.
    assert allowed(v=verdict(into="Untitled - Notepad", reason="the click only focuses the text area"))


@pytest.mark.parametrize("raw,label", [
    ("press win", "Pressed Win"), ("press return", "Pressed Return"), ("type hello", "Typed your text"),
    ("click 12 34", "Clicked the screen"), ("click N42", "Clicked a control"),
    ("double 12 34", "Double-clicked"), ("scroll down 3", "Scrolled the view"),
    ("hotkey ctrl+l", "Used a keyboard shortcut"), ("done \"ok\"", "Checked the result"),
])
def test_friendly_labels_describe_actions_without_exposing_typed_text(raw, label):
    assert friendly_step(raw) == label


@pytest.fixture
def runner():
    changes = []
    r = EmberRunner(lambda: changes.append(1))
    r.submit = lambda coro: coro.close()  # timeline unit tests do not start a model task
    r.changes = changes
    yield r
    r.close()


def test_start_normalizes_request_and_rejects_empty_or_overlapping_tasks(runner):
    assert not runner.start("   ")
    assert runner.snapshot()["phase"] == "idle"
    assert runner.start("  Open   Notepad and type hello  ")
    snap = runner.snapshot()
    assert snap["phase"] == "working" and snap["title"] == "Open Notepad and type hello"
    assert snap["steps"] == [{"label": "Understanding your request", "status": "active", "meta": "thinking", "auto": False}]
    assert not runner.start("another task")
    assert not runner.set_mode("drive")
    assert "Finish or stop" in runner.snapshot()["note"]
    assert runner.snapshot()["mode"] == "dry-run"
    runner._phase = "done"
    runner.reset()
    assert runner.snapshot()["phase"] == "idle" and runner.snapshot()["steps"] == []
    assert runner.start("x" * 80)
    assert len(runner.snapshot()["title"]) == 44 and runner.snapshot()["title"].endswith("…")


def test_set_mode_persists_to_snapshot_and_notifies(runner):
    assert runner.snapshot()["mode"] == "dry-run"
    for mode in ("ask", "drive", "dry-run"):
        before = len(runner.changes)
        assert runner.set_mode(mode) is True
        assert runner.snapshot()["mode"] == mode
        assert len(runner.changes) == before + 1
    assert runner.set_mode("unknown") is False
    assert runner.snapshot()["mode"] == "dry-run"
    assert not hasattr(runner, "mode")


def test_set_auto_persists_to_snapshot_and_notifies(runner):
    before = len(runner.changes)
    runner.set_auto(False)
    assert runner.snapshot()["auto"] is False
    assert len(runner.changes) == before + 1
    runner.set_auto(True)
    assert runner.snapshot()["auto"] is True and len(runner.changes) == before + 2
    assert not hasattr(runner, "auto")


def test_observe_builds_a_truthful_timeline_and_ignores_late_events(runner):
    runner.start("Make a note")
    runner._observe({"type": "turn", "turn": 1})
    assert [(s["label"], s["status"]) for s in runner.snapshot()["steps"]] == [
        ("Looked at the screen", "done"), ("Thinking about the next step", "active")]
    runner._observe({"type": "turn", "turn": 2})
    assert [s["label"] for s in runner.snapshot()["steps"]].count("Looked at the screen") == 1
    runner._observe({"type": "action", "verb": "wait", "raw": "wait 900", "action": "allow", "auto": False})
    assert runner.snapshot()["steps"][-1]["label"] == "Thinking about the next step"
    runner._observe({"type": "action", "verb": "press", "raw": "press win", "action": "allow", "auto": False})
    snap = runner.snapshot()
    assert [(s["label"], s["status"], s["auto"]) for s in snap["steps"]] == [
        ("Looked at the screen", "done", False), ("Pressed Win", "done", False)]
    runner._observe({"type": "turn", "turn": 2})
    runner._observe({"type": "action", "verb": "click", "raw": "click 812 420", "action": "confirm", "auto": True})
    step = runner.snapshot()["steps"][-1]
    assert step == {"label": "Clicked the screen", "status": "done", "meta": "done", "auto": True}
    runner._observe({"type": "action", "verb": "click", "raw": "click 10 20", "action": "deny", "auto": False})
    step = runner.snapshot()["steps"][-1]
    assert step["status"] == "failed" and step["meta"] == "declined" and not step["auto"]
    runner._observe({"type": "action", "verb": "done", "raw": "done", "action": "allow"})
    assert runner.snapshot()["steps"][-1] == {"label": "Checked the result", "status": "active", "meta": "working", "auto": False}
    count = len(runner.changes)
    runner._observe({"type": "action", "verb": "press", "raw": "press a", "action": "allow"})
    assert len(runner.changes) == count + 1
    before = runner.snapshot()["steps"]
    runner._phase = "paused"
    runner._observe({"type": "turn", "turn": 3})
    assert runner.snapshot()["steps"] == before


def test_timeline_is_bounded(runner):
    runner.start("Many steps")
    for i in range(20):
        runner._observe({"type": "action", "verb": "press", "raw": "press a", "action": "allow"})
    assert len(runner.snapshot()["steps"]) == 7


def test_auto_can_release_a_waiting_routine_click_but_not_a_sensitive_one(runner):
    async def wait_for_gesture():
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        cmd, v = click(), verdict()
        runner._mode = "drive"
        runner._auto = False
        runner._phase = "waiting"
        runner._pending = {"id": "routine", "summary": "Click in Notepad", "reason": v.reason}
        runner._confirm_entries["routine"] = (fut, cmd, v)
        runner.set_auto(True)
        assert await asyncio.wait_for(fut, timeout=2) is True
        assert v.ember_auto is True
        runner._confirm_entries.clear()
        runner._pending = None
        runner._phase = "working"
        fut2 = loop.create_future()
        sensitive = verdict(into="Email - Send")
        runner._confirm_entries["sensitive"] = (fut2, click(), sensitive)
        runner._auto = False
        runner.set_auto(True)
        await asyncio.sleep(0.05)
        assert not fut2.done() and not hasattr(sensitive, "ember_auto")
        runner.resolve_confirm("sensitive", False)
        assert await asyncio.wait_for(fut2, timeout=2) is False
        runner._confirm_entries.clear()
        runner._phase = "done"
    asyncio.run_coroutine_threadsafe(wait_for_gesture(), runner._loop).result(timeout=5)
