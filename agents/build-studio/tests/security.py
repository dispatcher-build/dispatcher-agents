import asyncio
import http.client
import json
import os
import secrets
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
from lib import brain, broadcast


class Security(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = patch.object(main, "ROOT", Path(tmp.name) / "recordings")
        root.start()
        self.addCleanup(root.stop)
        self.coach = main.Coach(lambda *a: None)
        self.coach.start = lambda *a: None
        self.key = secrets.token_urlsafe(18)
        self.studio = main.Studio(self.coach, self.key, 0)
        self.addCleanup(self.studio.shutdown)
        self.host = f"127.0.0.1:{self.studio.port}"

    def call(self, endpoint, data=None, headers=None, key=None):
        client = http.client.HTTPConnection(self.host, timeout=3)
        try:
            client.request(
                "GET" if data is None else "POST",
                f"/{key or self.key}/{endpoint}",
                data,
                {"Origin": "http://" + self.host} if headers is None else headers,
            )
            reply = client.getresponse()
            return reply.status, reply.headers, reply.read()
        finally:
            client.close()

    def test_isolation(self):
        self.assertEqual(self.studio.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.call("api/state", key="wrong")[0], 404)
        self.assertEqual(
            self.call("api/state", headers={"Host": "invalid.example"})[0], 404
        )
        self.assertEqual(
            self.call("api/state", headers={"Sec-Fetch-Site": "cross-site"})[0], 404
        )
        status, headers, body = self.call("")
        self.assertEqual(status, 200)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn(str(main.ROOT).encode(), self.call("api/state")[2])

    def test_write_permissions(self):
        for headers in ({}, {"Origin": "https://invalid.example"}, {"Origin": "null"}):
            self.assertEqual(self.call("api/begin", b"{}", headers)[0], 403)
        self.assertEqual(self.call("api/begin", b"invalid")[0], 400)
        self.assertFalse(self.coach.open)

    def test_recording_protection(self):
        take = json.loads(self.call("api/begin", b"{}")[2])["id"]
        self.assertEqual(self.call("api/begin", b"{}")[0], 400)
        data = b"abc" * 1000
        self.assertEqual(self.call("api/chunk/" + take, data)[0], 200)
        self.assertEqual(self.call("api/discard/" + take, b"{}")[0], 400)
        self.assertEqual(self.call("api/finish/" + take, b"{}")[0], 200)
        for action in ("frames", "discard", "mark", "chunk"):
            self.assertEqual(self.call("api/" + action + "/" + take, b"{}")[0], 400)
        self.assertEqual(self.call("take/" + take)[2], data)

    def test_no_linked_video(self):
        take = self.coach.begin({})["id"]
        outside = main.ROOT.parent / "unrelated"
        outside.write_bytes(b"private")
        (main.ROOT / take / "take.webm").symlink_to(outside)
        self.assertEqual(self.call("take/" + take)[0], 404)

    def test_stream_keys(self):
        key = secrets.token_urlsafe(24)
        with patch.dict(os.environ, STUDIO_LOCAL_RTMP="0"):
            for server in (
                "file:///tmp",
                "https://example.org",
                "rtmp://127.0.0.1/live",
                "rtmp://name@host",
                "rtmp://host:99999/live",
            ):
                with self.assertRaises(ValueError) as raised:
                    broadcast.destination(dict(server=server, key=key))
                self.assertNotIn(key, str(raised.exception))
        with (
            patch.dict(os.environ, STUDIO_LOCAL_RTMP="1"),
            patch.object(main, "Broadcast") as sender,
        ):
            take = self.coach.begin(
                dict(
                    mime="video/webm",
                    broadcast=dict(server="rtmp://127.0.0.1/live", key=key),
                )
            )["id"]
            self.assertTrue(sender.called)
            self.coach.chunk(take, b"abc" * 1000)
            self.coach.finish(take)
            self.assertNotIn(key, json.dumps(self.coach.snapshot()))
            self.assertNotIn(key, (main.ROOT / take / "report.json").read_text())

    def test_assistant_boundary(self):
        with patch.dict(
            os.environ,
            SPEECH_AI="none",
            DISPATCHKIT_TOKEN="private",
            AWS_ACCESS_KEY_ID="private",
            ANTHROPIC_API_KEY="private",
        ):
            self.assertFalse(brain.label())
            self.assertNotIn("private", brain.tool_env().values())

    def test_status(self):
        worker = main.SpeechCoach()
        worker.coach = self.coach
        result = asyncio.run(worker.on_command({"text": "status"}))
        self.assertIn("streaming 0", result["text"])
        self.assertNotIn(self.key, str(result))


if __name__ == "__main__":
    unittest.main()
