#!/usr/bin/env python3
"""Loopback bridge between Freefall and OpenCode Go.

Freefall's OpenAI-compatible provider cannot add the x-opencode-session
header that OpenCode Go requires. This bridge listens on 127.0.0.1 only,
adds that header, and forwards chat-completion requests (including SSE
streams) to OpenCode Go. The bearer key is read from OpenCode's own
auth.json at request time, so there is no second copy of the key on disk.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

SERVICE = "freefall-opencode-go-bridge"
VERSION = "1.2.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8791
DEFAULT_UPSTREAM = "https://opencode.ai/inference/go/openai/v1/chat/completions"
USER_AGENT = "freefall-opencode-go-bridge/1.0"
MAX_REQUEST_BYTES = 64 * 1024 * 1024
SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
USAGE_TOKEN_FIELDS = (
    "prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens", "reasoning_tokens",
)
MAX_SSE_LINE_BYTES = 1024 * 1024
IDLE_USAGE_TTL_SECONDS = 30 * 60


def _count(value) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def usage_numbers(usage: dict | None) -> dict[str, int]:
    """Keep only numeric token counters from a provider usage object."""
    if not isinstance(usage, dict):
        return {}
    prompt_details = usage.get("prompt_tokens_details")
    completion_details = usage.get("completion_tokens_details")
    raw = {
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "total_tokens": usage.get("total_tokens"),
        "cached_tokens": prompt_details.get("cached_tokens") if isinstance(prompt_details, dict) else usage.get("cached_tokens"),
        "reasoning_tokens": completion_details.get("reasoning_tokens") if isinstance(completion_details, dict) else usage.get("reasoning_tokens"),
    }
    return {key: n for key in USAGE_TOKEN_FIELDS if (n := _count(raw[key])) is not None}


def usage_log_fields(usage: dict | None) -> str:
    """Log counters only: never prompts, replies, tool arguments or headers."""
    counts = usage_numbers(usage)
    if "prompt_tokens" not in counts and "completion_tokens" not in counts:
        return "usage=unavailable"
    return " ".join(f"{key}={counts.get(key, '-')}" for key in USAGE_TOKEN_FIELDS)


class UsageTracker:
    """Read usage events from an SSE byte stream without changing any bytes."""

    def __init__(self) -> None:
        self.usage: dict | None = None
        self._pending = bytearray()
        self._discarding = False

    def _line(self, line: bytes) -> None:
        line = line.rstrip(b"\r")
        if not line.startswith(b"data:"):
            return
        payload = line[5:].strip()
        if not payload or payload == b"[DONE]":
            return
        try:
            event = json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            return
        if isinstance(event, dict) and isinstance(event.get("usage"), dict):
            counts = usage_numbers(event["usage"])
            if "prompt_tokens" in counts or "completion_tokens" in counts:
                self.usage = counts

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        if self._discarding:
            newline = chunk.find(b"\n")
            if newline < 0:
                return
            chunk = chunk[newline + 1:]
            self._discarding = False
        self._pending.extend(chunk)
        while (newline := self._pending.find(b"\n")) >= 0:
            self._line(bytes(self._pending[:newline]))
            del self._pending[:newline + 1]
        if len(self._pending) > MAX_SSE_LINE_BYTES:
            self._pending.clear()
            self._discarding = True

    def finish(self) -> None:
        if self._pending and not self._discarding:
            self._line(bytes(self._pending))
        self._pending.clear()
        self._discarding = False


class UsageMeter:
    """In-memory token totals for one active stretch, cleared after idle time.

    Only aggregate counters are retained. Expiry is checked on every read or
    record using a monotonic clock, so a quiet bridge forgets the totals after
    the TTL even if nobody polls it in the meantime.
    """

    def __init__(self, ttl_seconds: int = IDLE_USAGE_TTL_SECONDS, clock=time.monotonic):
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)) or ttl_seconds <= 0:
            raise ValueError("usage TTL must be positive")
        self._ttl = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._reset_locked()

    def _reset_locked(self) -> None:
        self._requests = 0
        self._totals = {key: 0 for key in USAGE_TOKEN_FIELDS}
        self._last_used: float | None = None

    def _expire_locked(self, now: float) -> bool:
        if self._last_used is not None and now - self._last_used >= self._ttl:
            self._reset_locked()
            return True
        return False

    def record(self, usage: dict | None) -> bool:
        counts = usage_numbers(usage)
        if "prompt_tokens" not in counts and "completion_tokens" not in counts:
            return False
        prompt = counts.get("prompt_tokens", 0)
        completion = counts.get("completion_tokens", 0)
        requested_total = counts.get("total_tokens")
        total = requested_total if requested_total is not None else prompt + completion
        now = self._clock()
        with self._lock:
            self._expire_locked(now)
            self._requests += 1
            for key in USAGE_TOKEN_FIELDS:
                self._totals[key] += total if key == "total_tokens" else counts.get(key, 0)
            self._last_used = now
        return True

    def snapshot(self) -> dict:
        now = self._clock()
        with self._lock:
            self._expire_locked(now)
            if self._last_used is None:
                expires_in = None
            else:
                expires_in = max(0, math.ceil(self._ttl - (now - self._last_used)))
            return {
                "requests": self._requests,
                **self._totals,
                "idle_ttl_seconds": self._ttl,
                "expires_in_seconds": expires_in,
            }


def log_paths() -> tuple[Path, Path, Path]:
    home = Path.home()
    cfg = home / ".config" / "freefall"
    return (
        home / ".local" / "share" / "opencode" / "auth.json",
        cfg / "opencode_go_session_id.txt",
        home / ".freefall" / "logs" / "opencode-go-bridge.log",
    )


def read_session_id(path: Path) -> str:
    try:
        existing = path.read_text(encoding="utf-8").strip()
        if SESSION_RE.fullmatch(existing):
            return existing
    except OSError:
        pass
    value = "freefall-" + secrets.token_hex(16)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value + "\n", encoding="utf-8")
    return value


def load_gateway_key(auth_path: Path) -> str:
    """Return the current OpenCode Go API key without logging it."""
    data = json.loads(auth_path.read_text(encoding="utf-8"))
    entry = data.get("opencode-go") if isinstance(data, dict) else None
    key = entry.get("key") if isinstance(entry, dict) else None
    if not isinstance(key, str) or not key.strip():
        raise ValueError("OpenCode Go key is missing from OpenCode's auth store")
    return key.strip()


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self, address, *, upstream: str, auth_path: Path, session_id: str, logger: logging.Logger,
        usage_meter: UsageMeter | None = None,
    ):
        super().__init__(address, BridgeHandler)
        self.upstream = upstream
        self.auth_path = auth_path
        self.session_id = session_id
        self.logger = logger
        self.started = time.monotonic()
        self.usage_meter = usage_meter if usage_meter is not None else UsageMeter()


class BridgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "FreefallOpenCodeGoBridge/1.2"
    sys_version = ""

    def log_message(self, fmt, *args):  # never write request logs to a console/pipe
        return

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.close_connection = True
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/_health":
            self._send_json(200, {
                "ok": True,
                "service": SERVICE,
                "version": VERSION,
                "upstream": self.server.upstream,
                "auth_store_present": self.server.auth_path.is_file(),
                "uptime_seconds": round(time.monotonic() - self.server.started, 1),
            })
            return
        if path == "/_usage":
            self._send_json(200, {"ok": True, "service": SERVICE, "version": VERSION, **self.server.usage_meter.snapshot()})
            return
        self._send_json(404, {"error": {"type": "not_found", "message": "Use POST /v1/chat/completions."}})

    def do_POST(self):
        started = time.monotonic()
        path = self.path.split("?", 1)[0]
        if path != "/v1/chat/completions":
            self._send_json(404, {"error": {"type": "not_found", "message": "Use POST /v1/chat/completions."}})
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send_json(411, {"error": {"type": "length_required", "message": "Content-Length is required."}})
            return
        if length < 0 or length > MAX_REQUEST_BYTES:
            self._send_json(413, {"error": {"type": "payload_too_large", "message": "Request body is too large."}})
            return
        body = self.rfile.read(length)
        model = "unknown"
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict) and isinstance(parsed.get("model"), str):
                model = parsed["model"][:100]
        except Exception:
            self._send_json(400, {"error": {"type": "invalid_request", "message": "Request body must be JSON."}})
            return
        try:
            key = load_gateway_key(self.server.auth_path)
        except Exception as exc:
            self.server.logger.error("request failed: model=%s status=503 reason=auth_store_unavailable (%s)", model, type(exc).__name__)
            self._send_json(503, {"error": {"type": "bridge_auth_error", "message": "OpenCode Go credentials are not available from OpenCode's auth store."}})
            return

        headers = {
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Accept-Encoding": "identity",
            "User-Agent": USER_AGENT,
            "x-opencode-session": self.server.session_id,
        }
        headers_sent = False
        try:
            with self.server.client.stream("POST", self.server.upstream, content=body, headers=headers) as response:
                self.close_connection = True
                self.send_response(response.status_code)
                content_type = response.headers.get("content-type")
                if content_type:
                    self.send_header("Content-Type", content_type)
                for name in ("cache-control", "retry-after"):
                    value = response.headers.get(name)
                    if value:
                        self.send_header(name, value)
                self.send_header("Connection", "close")
                self.end_headers()
                headers_sent = True
                tracker = UsageTracker()
                for chunk in response.iter_raw():
                    if chunk:
                        tracker.feed(chunk)
                        self.wfile.write(chunk)
                        self.wfile.flush()
                tracker.finish()
                self.server.usage_meter.record(tracker.usage)
                ms = int((time.monotonic() - started) * 1000)
                self.server.logger.info("model=%s status=%s ms=%s %s", model, response.status_code, ms, usage_log_fields(tracker.usage))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
            ms = int((time.monotonic() - started) * 1000)
            if "tracker" in locals():
                self.server.usage_meter.record(tracker.usage)
            usage = usage_log_fields(tracker.usage) if "tracker" in locals() else "usage=incomplete"
            self.server.logger.warning("client disconnected model=%s headers_sent=%s ms=%s %s (%s)", model, headers_sent, ms, usage, type(exc).__name__)
        except httpx.HTTPError as exc:
            ms = int((time.monotonic() - started) * 1000)
            self.server.logger.error("upstream error model=%s headers_sent=%s ms=%s (%s: %s)", model, headers_sent, ms, type(exc).__name__, str(exc)[:180])
            if not headers_sent:
                self._send_json(502, {"error": {"type": "bridge_upstream_error", "message": "Could not reach OpenCode Go. See the local bridge log."}})
        except Exception as exc:
            ms = int((time.monotonic() - started) * 1000)
            self.server.logger.exception("unexpected bridge error model=%s headers_sent=%s ms=%s (%s)", model, headers_sent, ms, type(exc).__name__)
            if not headers_sent:
                self._send_json(500, {"error": {"type": "bridge_error", "message": "The local bridge hit an unexpected error."}})


def make_logger(path: Path) -> logging.Logger:
    path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(SERVICE)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = RotatingFileHandler(path, maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


def build_server(
    host: str, port: int, upstream: str, auth_path: Path, session_id: str, logger: logging.Logger,
    usage_meter: UsageMeter | None = None,
) -> BridgeServer:
    server = BridgeServer(
        (host, port), upstream=upstream, auth_path=auth_path, session_id=session_id, logger=logger,
        usage_meter=usage_meter,
    )
    server.client = httpx.Client(
        timeout=httpx.Timeout(connect=15.0, read=600.0, write=30.0, pool=10.0),
        follow_redirects=False,
    )
    return server


def main(argv=None) -> int:
    default_auth, default_session, default_log = log_paths()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default=DEFAULT_HOST)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--upstream", default=DEFAULT_UPSTREAM)
    p.add_argument("--auth-file", type=Path, default=default_auth)
    p.add_argument("--session-file", type=Path, default=default_session)
    p.add_argument("--log-file", type=Path, default=default_log)
    p.add_argument("--usage-ttl", type=int, default=IDLE_USAGE_TTL_SECONDS)
    args = p.parse_args(argv)
    if args.host != "127.0.0.1":
        p.error("this bridge only binds to 127.0.0.1")
    logger = make_logger(args.log_file)
    session_id = read_session_id(args.session_file)
    meter = UsageMeter(ttl_seconds=args.usage_ttl)
    server = build_server(args.host, args.port, args.upstream, args.auth_file, session_id, logger, usage_meter=meter)
    logger.info("starting %s %s on http://%s:%s/v1 upstream=%s", SERVICE, VERSION, args.host, args.port, args.upstream)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.client.close()
        server.server_close()
        logger.info("stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
