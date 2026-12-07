"""A disconnected panel must never replay or cancel an accepted remote task."""

import contextlib
import io
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_grokbot as fixtures
import grokbot as cli
import grokbot_gateway as gateway
import grokbot_sessions as sessions
from test_grokbot_retry import Server


BOT = fixtures.BOT


class ObservationTests(unittest.TestCase):
    setUp = fixtures.GrokBotTests.setUp
    conversation = fixtures.GrokBotTests.conversation

    def pending(self):
        c = self.conversation()
        c.ensure_session()
        self.gateway.send(BOT, "Original task", "nonce")
        c.session["pending"] = {"nonce": "nonce", "text": "Original task", "root": None,
                                "before": [], "shown": []}
        sessions.save(c.session)
        return c

    def test_417_is_retried_only_for_reads(self):
        with patch.object(gateway, "exchange", return_value=(417, b"")):
            with self.assertRaises(gateway.GrokError) as caught:
                gateway.post("https://box.cursorvm.com/api/x", {}, {})
        self.assertTrue(caught.exception.transient)
        server = Server(getAgentTranscriptTail=[caught.exception])
        self.assertEqual(gateway.Gateway(token="test", request=server, sleep=lambda _: None).transcript(BOT), [])
        self.assertEqual(server.calls.count("getAgentTranscriptTail"), 2)
        server = Server(SendGrokBotUserMessage=[caught.exception])
        with self.assertRaises(gateway.GrokError):
            gateway.Gateway(token="test", request=server).send(BOT, "Task", "nonce")
        self.assertEqual(server.calls.count("SendGrokBotUserMessage"), 1)

    def test_exhausted_gateway_retries_keep_observing_without_replay(self):
        for method in ("transcript", "agent"):
            with self.subTest(method=method):
                c = self.pending()
                c.wait = lambda _: None
                read = getattr(self.gateway, method)
                events = []
                with patch.object(self.gateway, method, side_effect=[
                        gateway.GrokError("HTTP 417", "rejected", transient=True),
                        gateway.GrokError("HTTP 502", "unknown", transient=True),
                        read(BOT), read(BOT)]), patch.object(c.output, "event", side_effect=events.append), \
                        contextlib.redirect_stdout(io.StringIO()):
                    c.turn()
                self.assertIsNone(sessions.load(BOT)["pending"])
                self.assertEqual(c.output.answer, "Verified.")
                notices = [e["text"] for e in events if e["type"] == "notice"]
                self.assertEqual(len(notices), 2)
                self.assertIn("without resending", notices[0])
                self.assertIn("Reconnected", notices[1])
        self.assertEqual(len(self.gateway.sent), 2)  # fixture sends only
        self.assertFalse(self.gateway.stopped)

    def test_permanent_read_error_preserves_request_and_explains_resume(self):
        c = self.pending()
        with patch.object(c, "report") as report, \
                patch.object(self.gateway, "transcript", side_effect=gateway.GrokError("HTTP 403", "rejected")), \
                self.assertRaisesRegex(gateway.GrokError, "Observation paused.*may still be running.*--resume " + BOT):
            c.turn()
        self.assertEqual(report.call_args.args, ("unknown",))
        self.assertEqual(sessions.load(BOT)["pending"]["nonce"], "nonce")
        self.assertEqual(len(self.gateway.sent), 1)
        self.assertFalse(self.gateway.stopped)

    def test_outage_expires_at_the_watch_deadline_and_preserves_request(self):
        c = self.pending()
        with patch.object(cli.time, "monotonic", side_effect=[0, 0, 0, 0, 1]), \
                patch.object(self.gateway, "transcript", side_effect=gateway.GrokError("Offline", transient=True)), \
                patch.object(c, "wait") as wait, contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaisesRegex(gateway.GrokError, "Observation timed out.*--resume " + BOT):
            c.turn()
        wait.assert_called_once_with(1)
        self.assertIsNotNone(sessions.load(BOT)["pending"])
        self.assertEqual(len(self.gateway.sent), 1)
        self.assertFalse(self.gateway.stopped)

    def test_escape_interrupts_reconnection_wait(self):
        c = self.pending()
        with patch.object(self.gateway, "transcript", side_effect=gateway.GrokError("Offline", transient=True)), \
                patch.object(c, "wait", side_effect=KeyboardInterrupt), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(KeyboardInterrupt):
            c.turn()
        self.assertIsNotNone(sessions.load(BOT)["pending"])

    def test_idle_poll_displays_delayed_callback_once_without_sending(self):
        c = self.conversation()
        with contextlib.redirect_stdout(io.StringIO()):
            c.turn("Start background work")
        cursor = (BOT, "answer")
        self.assertEqual(c.reply_cursor, cursor)
        self.assertEqual(sessions.load(BOT)["reply_anchor"], "answer")

        watcher = cli.IdleReplies(self.gateway)
        with patch.object(self.gateway, "transcript", side_effect=lambda _bot, limit: list(self.gateway.entries)) as read, \
                patch.object(cli.threading, "Thread",
                             side_effect=lambda target, args, daemon: Mock(start=lambda: target(*args))), \
                patch.object(cli.time, "monotonic", return_value=0) as clock:
            self.assertEqual(watcher.poll(cursor), (cursor, []))
            self.assertEqual(watcher.poll(cursor), (cursor, []))
            self.gateway.entries += [
                {"id": "card", "kind": "send-message", "message": {"type": "phone-call"}},
                {"id": "callback", "requestId": "background", "kind": "send-message",
                 "message": {"type": "text", "content": "Background result.\n<!-- grokbot-title: Test -->"}},
            ]
            clock.return_value = 3
            self.assertEqual(watcher.poll(cursor), (cursor, []))
            cursor, replies = watcher.poll(cursor)
            self.assertEqual((cursor, replies), ((BOT, "callback"), ["Background result."]))
            clock.return_value = 6
            watcher.poll(cursor)
            self.assertEqual(watcher.poll(cursor), (cursor, []))
            self.assertEqual(read.call_count, 3)
        self.assertEqual(len(self.gateway.sent), 1)
        self.assertFalse(self.gateway.stopped)
        self.assertEqual(self.gateway.approved, [])

    def test_idle_poll_rejects_stale_reads_and_new_user_turns(self):
        entries = [
            {"id": "answer", "kind": "send-message", "text": "Earlier result."},
            {"id": "callback", "kind": "send-message", "text": "Late result."},
            {"id": "prompt", "role": "user", "text": "Another prompt"},
            {"id": "other", "kind": "send-message", "text": "Another reply."},
        ]
        watcher = cli.IdleReplies(self.gateway)
        cursor = (BOT, "answer")
        self.assertEqual(watcher.follow(cursor, entries), (None, ["Late result."]))
        self.assertEqual(watcher.follow(cursor, entries[1:]), (cursor, []))
        pending = Mock()
        pending.get_nowait.return_value = entries
        watcher.inflight = (cursor, pending)
        new_cursor = ("different-bot", "answer")
        self.assertEqual(watcher.poll(new_cursor), (new_cursor, []))


if __name__ == "__main__":
    import unittest
    unittest.main()
