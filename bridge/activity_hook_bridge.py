#!/usr/bin/env python3
# Copyright (c) 2026 kuromoka
# Licensed under the Apache License, Version 2.0 (see LICENSE).

"""Minimal webhook receiver for Garmin Connect IQ onActivityCompleted events.

Standard library only. Mirrors the design of `pebble_ring_bridge.py` in
meta/muse-gadget-sdk: it holds no Muse credentials and optionally forwards
each event to a running `musegadget` service via `send-user-msg`.

Environment variables:
  HOOK_SECRET_FILE      Path to file containing the shared webhook token (required).
  HOOK_PORT             TCP port to listen on (default: 8788).
  HOOK_HOST             Bind host (default: 127.0.0.1).
  HOOK_MUSE_SESSION_ID  Optional Muse side-chat session ID. When set, forwards
                        a short event message using `musegadget send-user-msg`.
  MUSEGADGET            Path to the musegadget binary (default: musegadget).
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs, urlparse

log = logging.getLogger("garmin-activity-hook")

MAX_BODY_BYTES = 16 * 1024
SEND_TIMEOUT_S = 100

# Common Toybox.Activity.SPORT_* numeric values.
SPORT_NAMES = {
    0: "generic",
    1: "running",
    2: "cycling",
    5: "swimming",
    10: "training",
    11: "walking",
    15: "rowing",
    17: "hiking",
}


def sport_label(sport_id: object) -> str:
    if isinstance(sport_id, int) and not isinstance(sport_id, bool):
        return SPORT_NAMES.get(sport_id, f"sport-{sport_id}")
    return "unknown"


def presented_token(headers, query: dict) -> bytes:
    auth = headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[len("Bearer ") :].strip().encode("utf-8")
    header_tok = headers.get("X-Hook-Token", "").strip()
    if header_tok:
        return header_tok.encode("utf-8")
    q_tok = query.get("token", [""])[0].strip()
    return q_tok.encode("utf-8")


def format_event_message(payload: dict) -> str:
    sport = sport_label(payload.get("sport"))
    return (
        f"Garmin activity completed ({sport}). "
        "Please check the latest activity via Garmin Connect Personal API and summarize it."
    )


def forward_to_muse(message: str, session_id: str, binary: str = "musegadget") -> tuple[bool, str]:
    cmd = [binary, "send-user-msg", "--session-id", session_id, "-"]
    try:
        res = subprocess.run(cmd, input=message, text=True, capture_output=True, timeout=SEND_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, type(exc).__name__
    detail = (res.stdout or res.stderr).strip()[:200]
    return res.returncode == 0, detail


class ActivityHookServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        *,
        secret: str,
        session_id: Optional[str] = None,
        musegadget_bin: str = "musegadget",
        forwarder: Optional[Callable[[str, str, str], tuple[bool, str]]] = None,
    ) -> None:
        self.secret_bytes = secret.encode("utf-8")
        self.session_id = session_id
        self.musegadget_bin = musegadget_bin
        self.forwarder = forwarder or forward_to_muse
        super().__init__(address, ActivityHookHandler)


class ActivityHookHandler(BaseHTTPRequestHandler):
    server: ActivityHookServer  # type: ignore[assignment]

    def log_message(self, fmt: str, *args) -> None:  # noqa: A002
        # Never log query strings (may contain ?token=...).
        log.debug("%s %s %s", self.address_string(), self.command, urlparse(self.path).path)

    def _reply(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if urlparse(self.path).path == "/health":
            self._reply(200, {"ok": True})
            return
        self._reply(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/event":
            self._reply(404, {"ok": False, "error": "not found"})
            return
        query = parse_qs(parsed.query)
        if not hmac.compare_digest(presented_token(self.headers, query), self.server.secret_bytes):
            self._reply(401, {"ok": False, "error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._reply(400, {"ok": False, "error": "invalid content-length"})
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            self._reply(400, {"ok": False, "error": "body size out of range"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._reply(400, {"ok": False, "error": "invalid json"})
            return
        if not isinstance(payload, dict) or payload.get("event") != "activity_completed":
            self._reply(400, {"ok": False, "error": "expected activity_completed event"})
            return

        sport = sport_label(payload.get("sport"))
        message = format_event_message(payload)
        log.info("received activity_completed (sport=%s)", sport)

        if self.server.session_id:
            delivered, detail = self.server.forwarder(message, self.server.session_id, self.server.musegadget_bin)
            if not delivered:
                log.warning("forward failed: %s", detail)
                self._reply(502, {"ok": False, "sport": sport, "error": "forward failed"})
                return
            self._reply(200, {"ok": True, "sport": sport, "forwarded": True})
            return

        self._reply(200, {"ok": True, "sport": sport, "forwarded": False})


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    secret_path = os.environ.get("HOOK_SECRET_FILE", "")
    if not secret_path:
        raise SystemExit("HOOK_SECRET_FILE is required")
    secret = Path(secret_path).expanduser().read_text(encoding="utf-8").strip()
    if not secret:
        raise SystemExit("HOOK_SECRET_FILE is empty")

    host = os.environ.get("HOOK_HOST", "127.0.0.1")
    port = int(os.environ.get("HOOK_PORT", "8788"))
    session_id = os.environ.get("HOOK_MUSE_SESSION_ID") or None
    binary = os.environ.get("MUSEGADGET", "musegadget")

    server = ActivityHookServer(
        (host, port),
        secret=secret,
        session_id=session_id,
        musegadget_bin=binary,
    )
    log.info("listening on %s:%d (forwarding=%s)", host, port, "on" if session_id else "off")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
