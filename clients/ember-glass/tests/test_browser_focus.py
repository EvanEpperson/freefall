"""Auto may answer browser address-bar Enter; all other input stays manual."""
from __future__ import annotations

import asyncio
import math
from types import SimpleNamespace

import pytest

from ember_glass.approval import EmberSafetyGate, is_return_press, routine_navigation_allowed
from ember_glass.runner import MAX_AUTO_BROWSER_ENTERS_PER_TASK, EmberRunner, navigation_question


def press(**overrides):
    values = dict(verb="press", raw="press return", args={"keys": ["return"]})
    values.update(overrides)
    return SimpleNamespace(**values)


def nav_evidence(**overrides):
    values = dict(role="address_bar", container="LocationBarView", toolbar="ToolbarView", frame="Chrome_WidgetWin_1", browser="chrome.exe")
    values.update(overrides)
    return values


def nav_verdict(**overrides):
    values = dict(action="confirm", risk=0.05, force=False, into="Google - Google Chrome", ember_navigation_evidence=nav_evidence())
    values.update(overrides)
    return SimpleNamespace(**values)


_DEFAULT = object()


def allowed(cmd=None, v=None, evidence=_DEFAULT, **options):
    if cmd is None:
        cmd = press()
    if v is None:
        v = nav_verdict()
    if evidence is _DEFAULT:
        evidence = getattr(v, "ember_navigation_evidence", None)
    options.setdefault("auto", True)
    options.setdefault("mode", "drive")
    return routine_navigation_allowed(cmd, v, evidence, **options)


def test_exact_plain_return_command_is_required():
    assert is_return_press(press())
    assert is_return_press(press(args={"keys": ("return",)}))
    for bad in (
        press(args={"keys": ["return", "shift"]}), press(args={"keys": ["shift", "return"]}),
        press(args={"keys": ["enter"]}), press(args={"keys": ["return", "return"]}),
        press(args={"keys": "return"}), press(args={"keys": []}), press(args={"text": "return"}),
        press(args={"keys": [1]}), press(args=[{"keys": ["return"]}]), press(args=None),
        press(verb="hotkey", args={"keys": ["return"]}), press(verb="type", args={"keys": ["return"]}),
        press(verb="click", args={"keys": ["return"]}), press(raw="press shift+return", args={"keys": ["shift", "return"]}),
    ):
        assert not is_return_press(bad)
        assert not allowed(bad)


def test_only_drive_with_auto_and_low_numeric_risk_can_answer_enter():
    assert allowed()
    for options in (dict(auto=False), dict(mode="ask"), dict(mode="dry-run"), dict(mode="unknown"), dict(mode="DRIVE")):
        assert not allowed(**options)
    for risk in (None, "0.05", True, False, -0.001, 0.35, 0.6, math.nan, math.inf, -math.inf):
        assert not allowed(v=nav_verdict(risk=risk))
    for risk in (0, 0.0, 0.05, 0.349):
        assert allowed(v=nav_verdict(risk=risk))


@pytest.mark.parametrize("action", ["allow", "deny", "", None])
def test_auto_answers_only_an_upstream_confirmation(action):
    assert not allowed(v=nav_verdict(action=action))


@pytest.mark.parametrize("browser", ["firefox.exe", "iexplore.exe", "chrome.exe.evil", "chrome.exe ", "", None, 42])
def test_only_supported_native_browser_evidence_counts(browser):
    assert not allowed(v=nav_verdict(ember_navigation_evidence=nav_evidence(browser=browser)))


@pytest.mark.parametrize("browser", ["chrome.exe", "msedge.exe", "brave.exe", "chromium.exe"])
def test_supported_browsers(browser):
    assert allowed(v=nav_verdict(ember_navigation_evidence=nav_evidence(browser=browser)))


def test_spoofed_or_incomplete_toolbar_evidence_is_rejected():
    for key, bad in (("role", "edit"), ("container", "Document"), ("toolbar", ""), ("frame", "MozillaWindowClass"), ("role", None)):
        assert not allowed(evidence=nav_evidence(**{key: bad}))
    baseline = nav_evidence()
    for key in baseline:
        missing = dict(baseline)
        missing.pop(key)
        assert not allowed(evidence=missing)
    for bad in (None, (), [], {}, "address_bar", 1):
        assert not allowed(evidence=bad)


def test_click_and_password_evidence_do_not_authorize_enter():
    click_v = nav_verdict(ember_click_review=True, ember_click_evidence=(dict(role="button", names=("Search",), dialog=""),))
    assert not allowed(v=click_v, evidence=click_v.ember_click_evidence)
    assert not allowed(evidence=nav_evidence(role="password_edit"))


@pytest.fixture
def runner():
    r = EmberRunner(lambda: None)
    yield r
    r.close()


def test_auto_navigation_checks_focus_and_marks_only_that_verdict(runner):
    calls = []
    runner._mode = "drive"
    runner._auto = True
    runner._focus_target = lambda: calls.append(1) or True
    v = nav_verdict()
    assert runner._claim_auto_navigation(press(), v) == "approved"
    assert v.ember_auto is True and len(calls) == 1 and runner._auto_enter_count == 1
    # A plain allow is not a confirmation; toggling Auto cannot invent one.
    allow_v = nav_verdict(action="allow")
    assert runner._claim_auto_navigation(press(), allow_v) == "budget" and not hasattr(allow_v, "ember_auto")
    assert len(calls) == 1
    runner._auto = False
    off = nav_verdict()
    assert runner._claim_auto_navigation(press(), off) == "policy" and not hasattr(off, "ember_auto") and len(calls) == 1


def test_focus_failure_or_exception_withholds_navigation_auto_approval(runner):
    runner._mode = "drive"
    runner._auto = True
    for callback in (lambda: False, lambda: (_ for _ in ()).throw(RuntimeError("desktop unavailable"))):
        runner._focus_target = callback
        v = nav_verdict()
        assert runner._claim_auto_navigation(press(), v) == "focus"
        assert not hasattr(v, "ember_auto")


def test_second_plain_return_reports_budget_even_without_fresh_omnibox_evidence(runner):
    runner._mode = "drive"
    runner._auto = True
    runner._focus_target = lambda: True
    first = nav_verdict()
    assert runner._claim_auto_navigation(press(), first) == "approved"
    # After navigation the page may own focus; the person still gets a useful reason.
    for evidence in (None, nav_evidence(browser="firefox.exe")):
        second = nav_verdict(ember_navigation_evidence=evidence, action="allow")
        assert runner._claim_auto_navigation(press(), second) == "budget"
        assert not hasattr(second, "ember_auto")
    # Clicks and modified Return are not navigation decisions.
    assert runner._claim_auto_navigation(SimpleNamespace(verb="click", raw="click 1 1", args={}), nav_verdict()) == "policy"
    assert runner._claim_auto_navigation(press(args={"keys": ["shift", "return"]}), nav_verdict()) == "policy"
    assert runner._auto_enter_count == 1


def test_only_one_address_bar_enter_is_automatic_per_task(runner):
    calls = []
    runner._mode = "drive"
    runner._auto = True
    runner._focus_target = lambda: calls.append(1) or True
    first = nav_verdict()
    assert runner._claim_auto_navigation(press(), first) == "approved"
    second = nav_verdict()
    assert runner._claim_auto_navigation(press(), second) == "budget"
    assert not hasattr(second, "ember_auto") and runner._auto_enter_count == 1 and len(calls) == 1
    assert MAX_AUTO_BROWSER_ENTERS_PER_TASK == 1
    runner._phase = "done"
    assert runner.start("A fresh browser request")
    third = nav_verdict()
    assert runner._claim_auto_navigation(press(), third) == "approved" and third.ember_auto is True
    assert runner._auto_enter_count == 1 and runner._auto_click_count == 0


def test_withheld_navigation_does_not_consume_the_budget(runner):
    runner._mode = "drive"
    runner._auto = True
    runner._focus_target = lambda: False
    first = nav_verdict()
    assert runner._claim_auto_navigation(press(), first) == "focus" and runner._auto_enter_count == 0
    runner._focus_target = lambda: True
    second = nav_verdict()
    assert runner._claim_auto_navigation(press(), second) == "approved" and runner._auto_enter_count == 1


def test_manual_approval_is_withdrawn_if_target_app_cannot_be_restored(runner):
    async def scenario():
        loop = asyncio.get_running_loop()
        results = []
        for verb, allowed_focus in (("press", False), ("press", True), ("type", False), ("click", False)):
            cmd = press(verb=verb) if verb == "press" else SimpleNamespace(verb=verb, raw=verb + " text", args={})
            fut = loop.create_future()
            runner._confirm_entries["case"] = (fut, cmd, nav_verdict())
            runner._focus_target = lambda ok=allowed_focus: ok
            runner._resolve_on_loop("case", True)
            results.append(fut.result())
            runner._confirm_entries.clear()
        return results
    assert asyncio.run_coroutine_threadsafe(scenario(), runner._loop).result(timeout=5) == [False, True, False, True]


def test_navigation_questions_tell_the_person_why_it_paused():
    v = nav_verdict(reason="the focused element is unknown")
    for code, phrase in (("budget", "one address-bar Enter for this task"), ("focus", "bring your browser back to the front"), ("unverified", "focused address bar")):
        summary, reason = navigation_question(v, "fallback", code)
        assert summary == "Press Return in the browser address bar" and phrase in reason
    assert navigation_question(v, "fallback", "policy") == ("fallback", "the focused element is unknown")


def test_gate_reads_omnibox_only_live_and_only_for_return():
    async def scenario():
        calls = []
        def lookup():
            calls.append(1)
            return nav_evidence()
        gate = EmberSafetyGate(None, live=True, confirmations=True, focus_lookup=lookup, click_lookup=lambda *_: None)
        v = await gate.assess(press())
        assert v.ember_navigation_evidence == nav_evidence() and len(calls) == 1
        v2 = await gate.assess(press(args={"keys": ["return", "shift"]}))
        assert getattr(v2, "ember_navigation_evidence", None) is None and len(calls) == 1
        v3 = await gate.assess(SimpleNamespace(verb="click", raw="click 1 1", args={"x": 1, "y": 1}, index=0))
        assert not hasattr(v3, "ember_navigation_evidence") and len(calls) == 1
        dry = EmberSafetyGate(None, live=False, confirmations=True, focus_lookup=lookup, click_lookup=lambda *_: None)
        v4 = await dry.assess(press())
        assert v4.ember_navigation_evidence is None and len(calls) == 1
    asyncio.run(scenario())


def test_gate_fails_closed_when_focus_reader_is_unavailable_or_raises():
    async def scenario():
        for lookup in (lambda: None, lambda: (_ for _ in ()).throw(RuntimeError("UIA unavailable"))):
            gate = EmberSafetyGate(None, live=True, confirmations=True, focus_lookup=lookup)
            v = await gate.assess(press())
            assert v.ember_navigation_evidence is None
    asyncio.run(scenario())
