"""Read Ember's recent token total from the local OpenCode Go bridge.

The meter lives only in the loopback bridge's memory. This client never sees
prompts, replies or credentials and fails soft when the bridge is unavailable.
"""
from __future__ import annotations

import json
import urllib.request
from typing import Any

USAGE_URL = "http://127.0.0.1:8791/_usage"
MAX_RESPONSE_BYTES = 64 * 1024
_COUNT_FIELDS = (
    "requests", "total_tokens", "prompt_tokens", "completion_tokens",
    "cached_tokens", "reasoning_tokens",
)


def unavailable_usage() -> dict[str, Any]:
    """A stable shape for the UI when the local meter cannot be read."""
    return {
        "available": False,
        "requests": 0,
        "total_tokens": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cached_tokens": 0,
        "reasoning_tokens": 0,
        "idle_ttl_seconds": 1800,
        "expires_in_seconds": None,
    }


def _count(value: Any) -> int | None:
    # Exact integers only: booleans, floats, strings and negatives are refused.
    if type(value) is int and value >= 0:
        return value
    return None


def normalize_usage(payload: Any) -> dict[str, Any]:
    """Copy only validated aggregate counters from an untrusted JSON reply."""
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return unavailable_usage()
    counts = {key: _count(payload.get(key)) for key in _COUNT_FIELDS}
    ttl = _count(payload.get("idle_ttl_seconds"))
    if any(value is None for value in counts.values()) or ttl is None or ttl <= 0:
        return unavailable_usage()
    expires = payload.get("expires_in_seconds")
    if expires is not None and _count(expires) is None:
        return unavailable_usage()
    return {
        "available": True,
        **counts,
        "idle_ttl_seconds": ttl,
        "expires_in_seconds": expires,
    }


class UsageClient:
    """Short-timeout loopback GET; network failures are a normal empty result."""

    def __init__(self, endpoint: str = USAGE_URL, timeout: float = 0.35):
        self.endpoint = endpoint
        self.timeout = timeout
        # Do not send a loopback request through a system HTTP proxy.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def read(self) -> dict[str, Any]:
        try:
            with self._opener.open(self.endpoint, timeout=self.timeout) as response:
                if getattr(response, "status", None) != 200:
                    return unavailable_usage()
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                return unavailable_usage()
            return normalize_usage(json.loads(raw))
        except Exception:
            # The widget still works if the bridge is restarting or absent.
            return unavailable_usage()
