"""Native caret memory is one exact control, one use, and strictly best effort."""
from __future__ import annotations

import ctypes
import os

import pytest

import ember_glass.native_click as native_click
from ember_glass.foreground import ForegroundTracker


class FakeWindow:
    def __init__(self, foreground: int = 7) -> None:
        self.foreground = foreground

    def GetForegroundWindow(self):
        return self.foreground

    def IsWindow(self, hwnd):
        return bool(hwnd)

    def IsWindowVisible(self, hwnd):
        return bool(hwnd)

    def GetWindowThreadProcessId(self, hwnd, pid):
        if pid is not None:
            owner = {7: 900, 8: 901}.get(hwnd, os.getpid())
            ctypes.cast(pid, ctypes.POINTER(ctypes.c_ulong))[0] = owner
        return 42

    def GetClassNameW(self, hwnd, buf, size):
        buf.value = "Chrome_WidgetWin_1" if hwnd == 7 else "Notepad"

    def GetWindowTextLengthW(self, hwnd):
        return len("Test window")


class FakeElement:
    def __init__(self, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    def SetFocus(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("caret disappeared")


@pytest.fixture
def tracker():
    t = ForegroundTracker()
    t._user32 = FakeWindow()
    return t


PROOF = {"role": "address_bar", "container": "LocationBarView", "toolbar": "ToolbarView", "frame": "Chrome_WidgetWin_1", "browser": "chrome.exe"}


def test_remember_focus_keeps_only_the_verified_native_element(tracker, monkeypatch):
    element = FakeElement()
    monkeypatch.setattr(native_click, "_focused_address_bar", lambda: (element, PROOF))
    assert tracker.remember_focus() is True
    assert tracker.remembered == 7 and tracker._focus_element is element and tracker._focus_hwnd == 7


@pytest.mark.parametrize("answer", [None, (None, PROOF), "bad"])
def test_remember_focus_stores_nothing_without_native_proof(tracker, monkeypatch, answer):
    old = FakeElement()
    tracker._focus_element, tracker._focus_hwnd = old, 7
    monkeypatch.setattr(native_click, "_focused_address_bar", lambda: answer)
    assert tracker.remember_focus() is False
    assert tracker._focus_element is None and tracker._focus_hwnd == 0
    assert old.calls == 0


def test_remember_focus_never_captures_ember_itself(tracker, monkeypatch):
    tracker._user32.foreground = 9  # other HWND, but this process owns it
    called = []
    monkeypatch.setattr(native_click, "_focused_address_bar", lambda: called.append(1))
    assert tracker.remember_focus() is False and not called and tracker._focus_element is None


def test_remember_focus_fails_best_effort_when_uia_raises(tracker, monkeypatch):
    def boom():
        raise RuntimeError("UIA unavailable")
    monkeypatch.setattr(native_click, "_focused_address_bar", boom)
    assert tracker.remember_focus() is False and tracker._focus_element is None


def test_focus_is_restored_once_only_to_its_original_window(tracker):
    element = FakeElement()
    tracker._focus_element, tracker._focus_hwnd = element, 7
    tracker._apply_focus_locked(8)
    assert element.calls == 0 and tracker._focus_element is element
    tracker._apply_focus_locked(7)
    assert element.calls == 1 and tracker._focus_element is None and tracker._focus_hwnd == 0
    tracker._apply_focus_locked(7)
    assert element.calls == 1


def test_focus_failure_does_not_retry_or_break_restore(tracker):
    element = FakeElement(fail=True)
    tracker._focus_element, tracker._focus_hwnd = element, 7
    tracker._apply_focus_locked(7)
    assert element.calls == 1 and tracker._focus_element is None


def test_switching_to_another_app_discards_saved_browser_caret(tracker):
    element = FakeElement()
    tracker._focus_element, tracker._focus_hwnd = element, 7
    tracker._user32.foreground = 8  # different process, another app
    assert tracker.observe() == 8
    assert tracker._focus_element is None and tracker._focus_hwnd == 0
    tracker._user32.foreground = 7
    tracker.observe()
    assert element.calls == 0


def test_already_foreground_restore_applies_the_saved_caret(tracker):
    element = FakeElement()
    tracker._focus_element, tracker._focus_hwnd = element, 7
    assert tracker.restore() is True and element.calls == 1
