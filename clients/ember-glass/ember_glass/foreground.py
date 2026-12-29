"""Remember and restore the app the person was using before Ember Glass.

Ember floats above other windows. Activating it to ask a question would
otherwise leave *Ember* as the foreground window when the brain posts keys or
text, so those keystrokes would not reach the app the person was looking at.
This module only restores a real, visible, non-Ember window that the person
themselves brought to the foreground. It never launches an app or chooses a
target on the model's behalf.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time
from typing import Any

log = logging.getLogger("ember_glass.foreground")

SW_SHOW = 5
SW_RESTORE = 9
GA_ROOT = 2


def _usable_win32() -> bool:
    return sys.platform == "win32"


class ForegroundTracker:
    """Track the last foreground window that belongs to another app."""

    def __init__(self, own_pid: int | None = None) -> None:
        self._own_pid = os.getpid() if own_pid is None else int(own_pid)
        self._last = 0
        # A native pointer, not a label or screen position. Only an omnibox
        # that Windows itself reports as focused immediately before Ember
        # steals the foreground is ever retained here.
        self._focus_element: Any = None
        self._focus_hwnd = 0
        self._lock = threading.RLock()
        self._user32: Any = None
        self._kernel32: Any = None
        if _usable_win32():
            self._user32 = ctypes.windll.user32
            self._kernel32 = ctypes.windll.kernel32
            # Explicit 64-bit handle types: ctypes otherwise truncates handles.
            self._user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
            self._user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
            self._user32.GetForegroundWindow.restype = ctypes.c_void_p
            self._user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            self._user32.GetAncestor.restype = ctypes.c_void_p
            self._user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
            self._user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
            self._kernel32.GetCurrentThreadId.restype = ctypes.c_ulong
            for name in ("IsWindow", "IsWindowVisible", "IsIconic", "BringWindowToTop", "SetForegroundWindow", "SetActiveWindow"):
                fn = getattr(self._user32, name)
                fn.argtypes = [ctypes.c_void_p]
                fn.restype = ctypes.c_int
            self._user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            self._user32.AttachThreadInput.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int]
            self._user32.SwitchToThisWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            self._user32.GetWindowTextLengthW.restype = ctypes.c_int

    def _pid(self, hwnd: int) -> int:
        pid = ctypes.c_ulong(0)
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def _class_name(self, hwnd: int) -> str:
        buf = ctypes.create_unicode_buffer(128)
        self._user32.GetClassNameW(hwnd, buf, len(buf))
        return buf.value

    def usable(self, hwnd: int) -> bool:
        """True only for a visible, titled window owned by another process."""
        if not self._user32 or not hwnd:
            return False
        try:
            if not self._user32.IsWindow(hwnd) or not self._user32.IsWindowVisible(hwnd):
                return False
            if self._pid(hwnd) == self._own_pid:
                return False
            if self._class_name(hwnd).startswith("Qt"):
                return False
            # Skip desktop shell surfaces and other untitled helpers.
            return self._user32.GetWindowTextLengthW(hwnd) > 0
        except Exception:
            return False

    def observe(self) -> int:
        """Remember the current foreground window if it is another app."""
        if not self._user32:
            return self._last
        with self._lock:
            try:
                current = int(self._user32.GetForegroundWindow() or 0)
                if current and self.usable(current):
                    self._last = current
                    if self._focus_element is not None and current != self._focus_hwnd:
                        self._focus_element = None
                        self._focus_hwnd = 0
            except Exception:
                log.exception("could not observe foreground window")
            return self._last

    def remember_focus(self) -> bool:
        """Save the person's current address-bar caret before borrowing focus.

        Called synchronously while their app is still foreground. Only the
        already-validated Chromium omnibox is retained. Other controls are not
        stored or replayed. A failure simply means no inner focus restoration.
        """
        if not self._user32:
            return False
        with self._lock:
            self._focus_element = None
            self._focus_hwnd = 0
            try:
                current = int(self._user32.GetForegroundWindow() or 0)
                if not current or not self.usable(current):
                    return False
                from ember_glass.native_click import _focused_address_bar
                got = _focused_address_bar()
                if got is None:
                    return False
                element, _proof = got
                if element is None:
                    return False
                # Keep the outer window observed alongside the focused control.
                self._last = current
                self._focus_element = element
                self._focus_hwnd = current
                return True
            except Exception:
                log.warning("could not remember native address-bar focus")
                return False

    def forget_focus(self) -> None:
        """Drop an unused caret reservation; never restore a stale control."""
        with self._lock:
            self._focus_element = None
            self._focus_hwnd = 0

    def _apply_focus_locked(self, hwnd: int) -> None:
        """Return the caret only to the exact native control saved earlier."""
        element = self._focus_element
        if element is None or self._focus_hwnd != hwnd:
            return
        self._focus_element = None
        self._focus_hwnd = 0
        try:
            element.SetFocus()
        except Exception:
            # No retry, no keystrokes, and no substitute target. The brain's
            # own live focus check still decides whether Enter may be Auto.
            log.warning("could not restore address-bar focus")

    @property
    def remembered(self) -> int:
        return self._last

    def restore(self) -> bool:
        """Bring the remembered app back for input; verify that it worked."""
        if not self._user32:
            return False
        with self._lock:
            return self._restore_locked()

    def _restore_locked(self) -> bool:
        self.observe()
        hwnd = self._last
        if not self.usable(hwnd):
            return False
        try:
            if int(self._user32.GetForegroundWindow() or 0) == hwnd:
                self._apply_focus_locked(hwnd)
                return True
            current_tid = int(self._kernel32.GetCurrentThreadId())
            foreground = int(self._user32.GetForegroundWindow() or 0)
            threads = []
            for other in (foreground, hwnd):
                tid = int(self._user32.GetWindowThreadProcessId(other, None)) if other else 0
                if tid and tid != current_tid and tid not in threads:
                    threads.append(tid)
            attached = [tid for tid in threads if self._user32.AttachThreadInput(current_tid, tid, True)]
            try:
                self._user32.ShowWindow(hwnd, SW_RESTORE if self._user32.IsIconic(hwnd) else SW_SHOW)
                self._user32.BringWindowToTop(hwnd)
                self._user32.SetForegroundWindow(hwnd)
                self._user32.SetActiveWindow(hwnd)
            finally:
                for tid in reversed(attached):
                    self._user32.AttachThreadInput(current_tid, tid, False)
            deadline = time.monotonic() + 0.25
            while time.monotonic() < deadline:
                if int(self._user32.GetForegroundWindow() or 0) == hwnd:
                    self._apply_focus_locked(hwnd)
                    return True
                time.sleep(0.01)
            # A restricted foreground transition may accept this legacy switch.
            self._user32.SwitchToThisWindow(hwnd, True)
            time.sleep(0.03)
            restored = int(self._user32.GetForegroundWindow() or 0) == hwnd
            if restored:
                self._apply_focus_locked(hwnd)
            return restored
        except Exception:
            log.exception("could not restore the previous app")
            return False


def foreground_window() -> int:
    """Current foreground HWND, for diagnostics and native focus checks."""
    if not _usable_win32():
        return 0
    return int(ctypes.windll.user32.GetForegroundWindow() or 0)
