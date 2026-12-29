"""UsageMeter: aggregate only token counts, reset after thirty idle minutes."""
from __future__ import annotations

import importlib.util
import json
import logging
import threading
import urllib.request
from pathlib import Path

import pytest

BRIDGE = Path(__file__).resolve().parents[1] / "bridge" / "opencode_go_bridge.py"
spec = importlib.util.spec_from_file_location("ember_test_bridge", BRIDGE)
assert spec is not None and spec.loader is not None
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def usage(prompt=100, completion=20, total=120, cached=40, reasoning=7):
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "prompt_tokens_details": {"cached_tokens": cached},
        "completion_tokens_details": {"reasoning_tokens": reasoning},
    }


def test_empty_meter_and_exact_aggregate_shape():
    meter = bridge.UsageMeter(clock=FakeClock())
    assert meter.snapshot() == {
        "requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
        "cached_tokens": 0, "reasoning_tokens": 0, "idle_ttl_seconds": 1800,
        "expires_in_seconds": None,
    }


def test_record_sums_provider_counts_without_keeping_content():
    clock = FakeClock()
    meter = bridge.UsageMeter(clock=clock)
    payload = usage()
    payload["choices"] = [{"message": {"content": "private reply"}}]
    assert meter.record(payload) is True
    clock.now += 10
    assert meter.record({"prompt_tokens": 2100, "completion_tokens": 39, "total_tokens": 2139, "cached_tokens": 1024, "reasoning_tokens": 29}) is True
    snap = meter.snapshot()
    assert snap == {
        "requests": 2, "prompt_tokens": 2200, "completion_tokens": 59, "total_tokens": 2259,
        "cached_tokens": 1064, "reasoning_tokens": 36, "idle_ttl_seconds": 1800,
        "expires_in_seconds": 1800,
    }
    assert "private reply" not in json.dumps(snap)
    assert "choices" not in snap


def test_missing_details_and_total_fall_back_without_affecting_other_counts():
    meter = bridge.UsageMeter(clock=FakeClock())
    assert meter.record({"prompt_tokens": 11, "completion_tokens": 4}) is True
    snap = meter.snapshot()
    assert snap["total_tokens"] == 15
    assert snap["cached_tokens"] == 0 and snap["reasoning_tokens"] == 0
    assert meter.record({"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}) is True
    assert meter.snapshot()["requests"] == 2


@pytest.mark.parametrize("raw", [None, {}, {"total_tokens": 9}, {"prompt_tokens": -1}, {"completion_tokens": True}, "nope"])
def test_invalid_or_incomplete_usage_is_not_counted(raw):
    meter = bridge.UsageMeter(clock=FakeClock())
    assert meter.record(raw) is False
    assert meter.snapshot()["requests"] == 0 and meter.snapshot()["total_tokens"] == 0


def test_expires_exactly_after_thirty_idle_minutes_and_last_activity_extends_it():
    clock = FakeClock()
    meter = bridge.UsageMeter(clock=clock)
    assert meter.record(usage()) is True
    clock.now += 900
    assert meter.record(usage()) is True
    assert meter.snapshot()["requests"] == 2
    clock.now += 1799.9
    assert meter.snapshot()["requests"] == 2
    assert meter.snapshot()["expires_in_seconds"] == 1
    clock.now += 0.1
    assert meter.snapshot() == {
        "requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
        "cached_tokens": 0, "reasoning_tokens": 0, "idle_ttl_seconds": 1800,
        "expires_in_seconds": None,
    }


def test_record_after_expiry_starts_a_new_stretch_not_a_continuation():
    clock = FakeClock()
    meter = bridge.UsageMeter(clock=clock)
    meter.record(usage())
    clock.now += 1800
    assert meter.record(usage(prompt=12, completion=3, total=15, cached=0, reasoning=1)) is True
    snap = meter.snapshot()
    assert snap["requests"] == 1 and snap["total_tokens"] == 15 and snap["cached_tokens"] == 0
    assert snap["expires_in_seconds"] == 1800


def test_snapshot_does_not_mutate_meter_and_polling_does_not_extend_ttl():
    clock = FakeClock()
    meter = bridge.UsageMeter(clock=clock)
    meter.record(usage())
    clock.now += 1000
    assert meter.snapshot()["requests"] == 1
    assert meter.snapshot()["expires_in_seconds"] == 800
    clock.now += 800
    assert meter.snapshot()["requests"] == 0


def test_ttl_validation_and_custom_short_ttl():
    for bad in (0, -1, True, "1800", None):
        with pytest.raises(ValueError):
            bridge.UsageMeter(ttl_seconds=bad)
    clock = FakeClock()
    meter = bridge.UsageMeter(ttl_seconds=2.5, clock=clock)
    meter.record(usage())
    clock.now += 2.0
    assert meter.snapshot()["expires_in_seconds"] == 1
    clock.now += 0.5
    assert meter.snapshot()["requests"] == 0


def test_concurrent_completed_requests_are_not_lost():
    meter = bridge.UsageMeter()
    workers = 8
    per_worker = 25
    barrier = threading.Barrier(workers)

    def work():
        barrier.wait()
        for _ in range(per_worker):
            meter.record(usage(prompt=30, completion=5, total=35, cached=10, reasoning=2))

    threads = [threading.Thread(target=work) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    snap = meter.snapshot()
    assert snap["requests"] == workers * per_worker
    assert snap["total_tokens"] == workers * per_worker * 35
    assert snap["cached_tokens"] == workers * per_worker * 10


def test_loopback_usage_endpoint_reports_meter_and_returns_after_reset(tmp_path):
    clock = FakeClock()
    meter = bridge.UsageMeter(clock=clock)
    meter.record(usage())
    logger = logging.getLogger("ember-usage-endpoint-test")
    logger.addHandler(logging.NullHandler())
    server = bridge.BridgeServer(
        ("127.0.0.1", 0), upstream="http://127.0.0.1:1/unused", auth_path=tmp_path / "auth.json",
        session_id="test-session", logger=logger, usage_meter=meter,
    )
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        url = f"http://127.0.0.1:{server.server_address[1]}/_usage"
        with opener.open(url, timeout=2) as response:
            payload = json.loads(response.read())
        assert payload["ok"] is True and payload["version"] == "1.2.0"
        assert payload["requests"] == 1 and payload["total_tokens"] == 120
        assert payload["expires_in_seconds"] == 1800 and payload["idle_ttl_seconds"] == 1800
        clock.now += 1800
        with opener.open(url, timeout=2) as response:
            reset = json.loads(response.read())
        assert reset["requests"] == 0 and reset["total_tokens"] == 0 and reset["expires_in_seconds"] is None
        with opener.open(url.replace("/_usage", "/_health"), timeout=2) as response:
            health = json.loads(response.read())
        assert health["ok"] is True and health["version"] == "1.2.0"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
