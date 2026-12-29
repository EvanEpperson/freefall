"""Ember Glass click approval layer.

Freefall SafetyGate already allows many low-risk commands without a prompt.
When a task runs on the desktop, Ember Glass adds a click checkpoint so a
person can choose between reviewing each click and letting Auto answer the
ordinary ones. This is a subclass of the real gate: its deny rules, forced
confirmations and safety scoring all run first. Ember never turns a deny or
an upstream confirmation into an approval.
"""

from __future__ import annotations

import inspect
import logging
import math
import re
from collections import OrderedDict
from typing import Any

from freefall.commands import element_dialog, element_names, element_role
from freefall.safety.gate import SafetyGate

from .native_click import target_record as _native_target_record

log = logging.getLogger("ember_glass.runner")

# Pointer gestures that Ember treats as clicks. Typing, key presses, scrolling,
# drags and other gestures keep the upstream gate policy unchanged.
ROUTINE_CLICK_VERBS = frozenset({"click", "double", "double_click"})

# A second, deliberately blunt guard in case a low score slips through a bad
# reading of the target. Ambiguous targets are never auto-approved.
DANGEROUS_TARGET = re.compile(
    r"\b(pay|buy|purchase|order|checkout|donate|transfer|send|submit|publish|post|"
    r"delete|remove|erase|format|uninstall|wipe|reset|confirm|authorize|approve|"
    r"sign|accept|agree|allow|install|update|upgrade|password|login|log\s*in|"
    r"sign\s*in|sign\s*up|credential|invoice|bank|deposit|withdraw|trade|"
    r"bid|sell|book|reserve|subscribe|check|continue|proceed|run|execute)\b",
    re.IGNORECASE,
)

# Named controls where an ordinary left click has a routine, local purpose.
# Checkboxes, switches, unknown widgets, and content with no readable target
# are deliberately absent: those clicks wait for the person.
ROUTINE_CLICK_ROLES = frozenset({
    "button", "pushbutton", "push button", "splitbutton", "split button",
    "menuitem", "menu item", "menubutton", "menu button", "popupbutton",
    "link", "hyperlink", "tab", "pagetab", "page tab",
    "textfield", "edit", "textbox", "text box", "textarea", "document",
})

# Upper bound on remembered in-flight assessments. The brain calls finalize
# for each assessed command; rejected or abandoned entries are simply evicted.
_MAX_PENDING = 128


def _target_record(element: dict[str, Any]) -> dict[str, Any]:
    """A compact record of what a click landed on, from the app, not the model."""
    return {
        "role": element_role(element),
        "names": tuple(element_names(element)),
        "dialog": element_dialog(element),
    }


def routine_click_allowed(cmd: Any, verdict: Any, *, auto: bool, mode: str) -> bool:
    """Whether Auto may answer yes for an ordinary click.

    The real gate first had to allow this click, and Ember had to route it
    through its own checkpoint. Only Drive with Auto on can release it. The
    upstream score must be a finite number below 0.35. The app must have
    reported a named, routine control, and neither the target nor the window
    nor the surrounding action may name a dangerous operation. Missing,
    unknown, ambiguous, or upstream-confirmed cases always reach the person.
    """
    if not auto or mode != "drive":
        return False
    if getattr(cmd, "verb", "") not in ROUTINE_CLICK_VERBS:
        return False
    if getattr(verdict, "action", "") != "confirm" or getattr(verdict, "force", False):
        return False
    if not str(getattr(verdict, "reason", "") or "").strip():
        return False
    if not getattr(verdict, "ember_click_review", False):
        return False  # never override a question the upstream gate chose to ask
    risk = getattr(verdict, "risk", None)
    if not isinstance(risk, (int, float)) or isinstance(risk, bool) or not math.isfinite(float(risk)):
        return False
    if not (0.0 <= float(risk) < 0.35):
        return False
    evidence = getattr(verdict, "ember_click_evidence", None)
    if not isinstance(evidence, tuple) or not evidence:
        return False
    # App text is untrusted. Inspect every reported target, not just the first.
    for target in evidence:
        if not isinstance(target, dict):
            return False
        role = str(target.get("role") or "").strip().lower()
        names = target.get("names")
        if role not in ROUTINE_CLICK_ROLES or not isinstance(names, tuple) or not names:
            return False
        if any(not isinstance(name, str) or not name.strip() for name in names):
            return False
        for name in names:
            if DANGEROUS_TARGET.search(name):
                return False
        if DANGEROUS_TARGET.search(str(target.get("dialog") or "")):
            return False
    target = " ".join(str(x or "") for x in (getattr(cmd, "raw", ""), getattr(verdict, "into", "")))
    return not bool(DANGEROUS_TARGET.search(target))


def click_target_identity(verdict: Any) -> tuple[tuple[str, tuple[str, ...]], ...] | None:
    """Return a stable key for every control a click was checked against.

    Repeat protection uses only identities the app actually reported. If any
    piece is missing or malformed, there is no identity and Auto must abstain.
    Deliberately excludes window titles and screen coordinates: the same named
    control counted twice is a repeat even if it moved or the title changed.
    """
    evidence = getattr(verdict, "ember_click_evidence", None)
    if not isinstance(evidence, tuple) or not evidence:
        return None
    identities = set()
    for target in evidence:
        if not isinstance(target, dict):
            return None
        role = str(target.get("role") or "").strip().lower()
        names = target.get("names")
        if not role or not isinstance(names, (tuple, list)) or not names:
            return None
        cleaned = tuple(name.strip() for name in names if isinstance(name, str) and name.strip())
        if not cleaned:
            return None
        identities.add((role, cleaned))
    return tuple(sorted(identities))


class EmberSafetyGate(SafetyGate):
    """The fork's real SafetyGate, with a review checkpoint on live clicks.

    The gate only exposes its user prompt for confirmations. For a click it
    had already allowed, remember what it saw; at finalize, turn that allow
    into a normal confirmation so the existing callback can either let Auto
    answer it or show the person Allow once / Not now. An upstream confirm
    (for example, a control the offline decider cannot read) is never marked
    for Auto and therefore stays manual. Dry runs never prompt.
    """

    def __init__(self, *args: Any, click_lookup: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._click_lookup = click_lookup or _native_target_record
        self._ember_clicks: OrderedDict[int, tuple[Any, tuple[dict[str, Any], ...]]] = OrderedDict()

    async def assess(self, *args: Any, **kwargs: Any) -> Any:
        bound = inspect.signature(SafetyGate.assess).bind_partial(self, *args, **kwargs)
        cmd = bound.arguments.get("cmd")
        verdict = await super().assess(*args, **kwargs)
        try:
            if cmd is not None and getattr(cmd, "verb", "") in ROUTINE_CLICK_VERBS:
                targets = list(bound.arguments.get("targets") or ())
                evidence = tuple(_target_record(el) if isinstance(el, dict) else {} for el in targets)
                native = None
                # Our runner has no Rust element table, so read the real desktop
                # control independently for a planned click. Only a click the
                # upstream gate already allowed can become an Auto candidate.
                if self.live and getattr(verdict, "action", None) == "allow":
                    frame = bound.arguments.get("frame")
                    if frame is not None:
                        try:
                            native = self._click_lookup(cmd, frame)
                        except Exception:
                            log.exception("native click target lookup failed")
                            native = None
                    if isinstance(native, dict) and native:
                        evidence += (native,)
                key = id(cmd)
                self._ember_clicks[key] = (verdict, evidence)
                self._ember_clicks.move_to_end(key)
                while len(self._ember_clicks) > _MAX_PENDING:
                    self._ember_clicks.popitem(last=False)
                log.info("click observed verb=%s reported=%s native_role=%s", cmd.verb, len(targets), native.get("role") if isinstance(native, dict) else None)
        except Exception:
            # A broken evidence read must fail closed in finalize, not break a run.
            log.exception("could not record click evidence")
        return verdict

    async def finalize(self, cmd: Any, v: Any) -> Any:
        remembered = self._ember_clicks.pop(id(cmd), None)
        if (
            remembered is not None
            and remembered[0] is v
            and getattr(cmd, "verb", "") in ROUTINE_CLICK_VERBS
            and v.action == "allow"
        ):
            # Keep the gate's risk score and backend. Only the disposition changes:
            # this low-risk click is now checked by Ember's callback.
            evidence = remembered[1]
            v.action = "confirm"
            v.reason = "ordinary click — Ember Glass click check"
            v.ember_click_review = True
            v.ember_click_evidence = evidence
        return await super().finalize(cmd, v)
