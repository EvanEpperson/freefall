"""Read the Windows control under a planned click, for Ember's click review.

This is a second, independent reading of the desktop. It does not trust the
model's description of a control: Windows UI Automation reports the control
at the actual screen point, and Ember only uses that reading to decide whether
the click is eligible for Auto. Any COM, permission, or reading failure simply
returns no evidence; the click then waits for the person.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from typing import Any

from freefall.act.mapping import Mapping

# Strongly named, local-purpose control types. Content areas, lists, checkboxes,
# toggles, and unknown widgets are deliberately not here.
_UIA_ROLES = {
    50000: "button",       # Button
    50005: "hyperlink",    # Hyperlink
    50011: "menuitem",     # MenuItem
    50019: "tab",          # TabItem
    50031: "splitbutton",  # SplitButton
}

_MAX_ANCESTORS = 16
_local = threading.local()


def screen_point(cmd: Any, frame: Any) -> tuple[int, int] | None:
    """The screen pixel a planned pointer click will land on, or None."""
    try:
        x, y = cmd.args["x"], cmd.args["y"]
        if isinstance(x, bool) or isinstance(y, bool):
            return None
        x, y = float(x), float(y)
        # Mapping clamps to the screenshot. Refuse an out-of-frame plan instead
        # of silently turning it into a click on the screen edge.
        if not (0 <= x < frame.width and 0 <= y < frame.height):
            return None
        gx, gy = Mapping.for_frame(frame).to_global(x, y)
        return int(round(gx)), int(round(gy))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None


def _automation() -> Any:
    """Per-thread UI Automation client, created only when needed."""
    if sys.platform != "win32":
        return None
    got = getattr(_local, "automation", None)
    if got is not None:
        return got
    # COM is apartment-scoped. The runner uses a worker thread; initialize that
    # thread lazily and retain its objects there.
    ole = ctypes.OleDLL("ole32")
    ole.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED; existing mode is fine
    import comtypes
    import comtypes.client
    module = comtypes.client.GetModule("UIAutomationCore.dll")
    client = comtypes.client.CreateObject(module.CUIAutomation, interface=module.IUIAutomation)
    _local.automation = (module, client)
    return _local.automation


def _clean(value: Any, limit: int = 200) -> str:
    if not isinstance(value, str):
        return ""
    value = "".join(ch if ch.isprintable() else " " for ch in value)
    return " ".join(value.split())[:limit]


def target_record(cmd: Any, frame: Any) -> dict[str, Any] | None:
    """A named, enabled Windows control under the planned click.

    Returns the same compact record shape as the Freefall client element table
    uses. The element must be onscreen, enabled, contain the click point, and
    have a nonempty accessible name. Its own automation id and ancestor window
    names are included for the policy's dangerous-word and dialog checks.
    """
    point = screen_point(cmd, frame)
    if point is None:
        return None
    try:
        got = _automation()
        if got is None:
            return None
        module, uia = got
        element = uia.ElementFromPoint(module.tagPOINT(*point))
        if not element:
            return None
        walker = uia.RawViewWalker
        target = None
        ancestors: list[str] = []
        for depth in range(_MAX_ANCESTORS):
            if not element:
                break
            pid = int(element.CurrentProcessId)
            control_type = int(element.CurrentControlType)
            cls = _clean(element.CurrentClassName, 100)
            name = _clean(element.CurrentName)
            # Never let Ember click itself through Auto (nor any Qt-owned
            # window: the native shell and its renderer are Qt processes).
            if pid == os.getpid() or cls.startswith("Qt"):
                return None
            if depth == 0:
                role = _UIA_ROLES.get(control_type)
                if role is None or not name or not bool(element.CurrentIsEnabled) or bool(element.CurrentIsOffscreen):
                    return None
                rect = element.CurrentBoundingRectangle
                left, top, right, bottom = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
                if not (left <= point[0] < right and top <= point[1] < bottom):
                    return None
                auto_id = _clean(element.CurrentAutomationId)
                names = (name,) if not auto_id or auto_id == name else (name, auto_id)
                target = {"role": role, "names": names}
            elif name:
                # Titles of the page, dialog, and owner windows provide context.
                ancestors.append(name)
                if len(ancestors) >= 6:
                    break
            if control_type == 50032 and depth > 0:  # reached its top-level window
                break
            element = walker.GetParentElement(element)
        if target is None:
            return None
        target["dialog"] = " / ".join(ancestors)
        return target
    except Exception:  # COM errors, missing generated interfaces, denied access
        return None

# Windows UI Automation control type for an edit field. The focused browser
# address bar is a native edit inside Chromium's toolbar, never page content.
_UIA_EDIT = 50004
_UIA_DOCUMENT = 50030
_UIA_WINDOW = 50032
_OMNIBOX_CLASS = "OmniboxViewViews"
_ADDRESS_BAR_BROWSERS = frozenset({"chrome.exe", "msedge.exe", "brave.exe", "chromium.exe"})


def _process_name(pid: int) -> str:
    """Executable basename for a process id, or empty when unavailable."""
    if sys.platform != "win32" or pid <= 0:
        return ""
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    handle = kernel32.OpenProcess(0x1000, 0, int(pid))  # QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(len(buf))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return os.path.basename(buf.value).casefold()
    finally:
        kernel32.CloseHandle(handle)


def _focused_address_bar() -> tuple[Any, dict[str, Any]] | None:
    """The focused native omnibox element and its proof, when both are valid.

    The names and classes here are read from the actual native toolbar, not a
    web page. Web inputs live under a Document control; the omnibox is an Edit
    inside LocationBarView/ToolbarView, owned by a supported browser binary.
    Anything unexpected, unreadable, password-like, or outside those toolbars
    returns None. The element is retained only to restore the user's existing
    caret after Ember borrowed the foreground; it is never a click target.
    """
    if sys.platform != "win32":
        return None
    try:
        got = _automation()
        if got is None:
            return None
        _module, uia = got
        element = uia.GetFocusedElement()
        if not element:
            return None
        pid = int(element.CurrentProcessId)
        if pid == os.getpid():
            return None
        if int(element.CurrentControlType) != _UIA_EDIT:
            return None
        if not bool(element.CurrentIsEnabled) or bool(element.CurrentIsOffscreen) or bool(element.CurrentIsPassword):
            return None
        if _clean(element.CurrentClassName, 100) != _OMNIBOX_CLASS or _clean(element.CurrentName, 100) != "Address and search bar":
            return None
        walker = uia.RawViewWalker
        parent = walker.GetParentElement(element)
        classes: list[str] = []
        frame_hwnd = 0
        for _depth in range(12):
            if not parent:
                return None
            if int(parent.CurrentProcessId) != pid:
                return None
            control_type = int(parent.CurrentControlType)
            cls = _clean(parent.CurrentClassName, 100)
            if cls.startswith("Qt") or control_type == _UIA_DOCUMENT:
                return None  # page content, or Ember's own shell: never Auto
            classes.append(cls)
            if control_type == _UIA_WINDOW:
                frame_hwnd = int(parent.CurrentNativeWindowHandle or 0)
                break
            parent = walker.GetParentElement(parent)
        else:
            return None
        if not frame_hwnd or not classes or classes[0] != "LocationBarView" or "ToolbarView" not in classes or classes[-1] != "Chrome_WidgetWin_1":
            return None
        browser = _process_name(pid)
        if browser not in _ADDRESS_BAR_BROWSERS:
            return None
        return element, {"role": "address_bar", "container": classes[0], "toolbar": "ToolbarView", "frame": classes[-1], "browser": browser}
    except Exception:
        return None


def address_bar_record() -> dict[str, Any] | None:
    """Native proof that Windows focus is in a Chromium browser address bar."""
    got = _focused_address_bar()
    return got[1] if got is not None else None
