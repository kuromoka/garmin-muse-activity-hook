"""Tests for activity_hook_bridge (stdlib only)."""

from __future__ import annotations

import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from activity_hook_bridge import ActivityHookServer, format_event_message, sport_label


class ActivityHookBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.forwarded = []

        def fake_forward(msg: str, session_id: str, binary: str):
            self.forwarded.append((msg, session_id, binary))
            return True, "ok"

        self.server = ActivityHookServer(
            ("127.0.0.1", 0),
            secret="test-secret",
            session_id="side-chat-123",
            musegadget_bin="musegadget",
            forwarder=fake_forward,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def test_sport_label_and_message(self) -> None:
        self.assertEqual(sport_label(1), "running")
        self.assertEqual(sport_label(999), "sport-999")
        self.assertEqual(sport_label(True), "unknown")
        self.assertIn("running", format_event_message({"sport": 1}))

    def test_health_and_auth(self) -> None:
        with urlopen(self._url("/health")) as resp:
            self.assertEqual(json.loads(resp.read()), {"ok": True})

        req = Request(
            self._url("/event"),
            data=json.dumps({"event": "activity_completed", "sport": 1}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req)
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()

    def test_event_forwards_via_query_token(self) -> None:
        req = Request(
            self._url("/event?token=test-secret"),
            data=json.dumps({"event": "activity_completed", "sport": 1, "sub_sport": 0}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req) as resp:
            data = json.loads(resp.read())
        self.assertEqual(data, {"ok": True, "sport": "running", "forwarded": True})
        self.assertEqual(len(self.forwarded), 1)
        self.assertEqual(self.forwarded[0][1], "side-chat-123")
        self.assertIn("running", self.forwarded[0][0])

    def test_rejects_unexpected_event(self) -> None:
        req = Request(
            self._url("/event"),
            data=json.dumps({"event": "other"}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer test-secret"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req)
        self.assertEqual(ctx.exception.code, 400)
        ctx.exception.close()


if __name__ == "__main__":
    unittest.main()
