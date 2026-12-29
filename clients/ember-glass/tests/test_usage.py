"""The Ember usage client accepts only sanitized counters and fails soft."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ember_glass.usage import MAX_RESPONSE_BYTES, UsageClient, normalize_usage, unavailable_usage


def good_payload(**overrides):
    payload = {
        "ok": True, "service": "freefall-opencode-go-bridge", "version": "1.2.0",
        "requests": 3, "total_tokens": 4450, "prompt_tokens": 4320,
        "completion_tokens": 130, "cached_tokens": 2048, "reasoning_tokens": 52,
        "idle_ttl_seconds": 1800, "expires_in_seconds": 1765,
    }
    payload.update(overrides)
    return payload


def test_normalize_keeps_only_known_validated_numeric_fields():
    result = normalize_usage(good_payload(api_key="never-copy", prompt="private text", future_field=[1, 2]))
    assert result == {
        "available": True, "requests": 3, "total_tokens": 4450, "prompt_tokens": 4320,
        "completion_tokens": 130, "cached_tokens": 2048, "reasoning_tokens": 52,
        "idle_ttl_seconds": 1800, "expires_in_seconds": 1765,
    }
    assert "never-copy" not in json.dumps(result) and "private text" not in json.dumps(result)


@pytest.mark.parametrize("expires", [None, 0, 1800])
def test_normalize_accepts_zero_and_null_remaining_time(expires):
    result = normalize_usage(good_payload(requests=0, total_tokens=0, expires_in_seconds=expires))
    assert result["available"] is True and result["expires_in_seconds"] == expires


@pytest.mark.parametrize("bad", [None, [], "ok", {}, {"ok": False}, {"ok": 1}])
def test_normalize_rejects_non_ok_payloads(bad):
    assert normalize_usage(bad) == unavailable_usage()


@pytest.mark.parametrize("key", ["requests", "total_tokens", "prompt_tokens", "completion_tokens", "cached_tokens", "reasoning_tokens", "idle_ttl_seconds"])
@pytest.mark.parametrize("bad", [None, True, False, -1, 1.5, "10", [], {}])
def test_normalize_rejects_missing_or_non_integer_counts(key, bad):
    assert normalize_usage(good_payload(**{key: bad}))["available"] is False


@pytest.mark.parametrize("bad", [0, -1, True, 1.5, "1800", None])
def test_normalize_rejects_invalid_ttl(bad):
    assert normalize_usage(good_payload(idle_ttl_seconds=bad)) == unavailable_usage()


@pytest.mark.parametrize("bad", [-1, True, 1.5, "soon", {}])
def test_normalize_rejects_invalid_expiry_but_allows_missing_optional_fields(bad):
    assert normalize_usage(good_payload(expires_in_seconds=bad)) == unavailable_usage()
    payload = good_payload()
    del payload["expires_in_seconds"]
    assert normalize_usage(payload)["expires_in_seconds"] is None


class FixtureServer:
    def __init__(self):
        self.status = 200
        self.body = json.dumps(good_payload()).encode()
        self.requests = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                owner.requests += 1
                if self.path != "/_usage":
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(owner.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(owner.body)))
                self.end_headers()
                self.wfile.write(owner.body)

            def log_message(self, fmt, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/_usage"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


def test_client_reads_real_loopback_json_and_updates_when_bridge_resets():
    with FixtureServer() as server:
        client = UsageClient(server.url, timeout=1)
        first = client.read()
        assert first["available"] is True and first["total_tokens"] == 4450 and first["expires_in_seconds"] == 1765
        server.body = json.dumps(good_payload(requests=0, total_tokens=0, prompt_tokens=0, completion_tokens=0, cached_tokens=0, reasoning_tokens=0, expires_in_seconds=None)).encode()
        second = client.read()
        assert second["available"] is True and second["total_tokens"] == 0 and second["expires_in_seconds"] is None
        assert server.requests == 2


@pytest.mark.parametrize("status,body", [
    pytest.param(404, b"{}", id="not-found"),
    pytest.param(500, b"{}", id="server-error"),
    pytest.param(200, b"not json", id="invalid-json"),
    pytest.param(200, b"{}", id="missing-ok"),
    pytest.param(200, b"[]", id="not-object"),
    pytest.param(200, b"x" * (MAX_RESPONSE_BYTES + 1), id="oversized"),
])
def test_client_fails_soft_for_bad_http_response_or_bad_json(status, body):
    with FixtureServer() as server:
        server.status, server.body = status, body
        assert UsageClient(server.url, timeout=1).read() == unavailable_usage()


def test_client_fails_soft_when_opener_raises():
    class Broken:
        def open(self, *args, **kwargs):
            raise OSError("bridge is restarting")

    client = UsageClient("http://127.0.0.1:1/_usage", timeout=0.05)
    client._opener = Broken()
    assert client.read() == unavailable_usage()


def test_unavailable_payload_has_stable_nonnegative_numeric_shape():
    result = unavailable_usage()
    assert result["available"] is False and result["idle_ttl_seconds"] == 1800
    for key in ("requests", "total_tokens", "prompt_tokens", "completion_tokens", "cached_tokens", "reasoning_tokens"):
        assert type(result[key]) is int and result[key] == 0
    assert result["expires_in_seconds"] is None
