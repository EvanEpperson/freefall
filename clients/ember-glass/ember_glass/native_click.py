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