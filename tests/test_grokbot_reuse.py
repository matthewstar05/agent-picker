import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import grokbot as cli
import grokbot_sessions as store


class FakeGateway:
    def __init__(self):
        self.bots = {}
        self.creations = []
        self.sends = []
        self.status_failure = None

    def warm(self):
        pass

    def create(self, name, description):
        ident = str(uuid.uuid4())
        self.creations.append(name)
        self.bots[ident] = []
        return {"id": ident}

    def agent(self, ident):
        if self.status_failure:
            raise self.status_failure
        if ident in self.bots:
            return {"id": ident, "isRunningTurn": False}
        return None

    def transcript(self, ident):
        return list(self.bots[ident])

    def send(self, ident, prompt, nonce, machine=None):
        self.sends.append((ident, prompt, nonce))
        self.bots[ident].extend([
            {"kind": "message", "id": nonce, "role": "user", "clientNonce": nonce, "requestId": nonce},
            {"kind": "send-message", "id": nonce + "-answer", "requestId": nonce,
             "message": {"type": "text", "content": f"Reply {len(self.sends)}\n" + cli.marker(nonce)}},
        ])


class ReuseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.gateway = FakeGateway()
        for mock in (
            patch.dict(os.environ, AGENT_PICKER_STATE_HOME=str(self.home / "state"), HERDR_ENV=""),
            patch.object(Path, "home", return_value=self.home),
            patch.object(cli, "Gateway", return_value=self.gateway),
            patch.object(cli, "file_by_week"),
            patch.object(cli.Conversation, "routed", return_value=None),
            patch.object(cli.time, "sleep"),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def invoke(self, prompt, *flags, cwd=None, status=0):
        cwd = cwd or self.home
        argv = ["-p", "--cloud", "--output-format", "json", "-C", str(cwd), *flags]
        with patch.object(Path, "cwd", return_value=cwd), patch.object(sys, "stdin", io.StringIO(prompt)), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(argv), status, output.getvalue())
        return json.loads(output.getvalue())

    def test_print_reuses_only_the_requested_scope(self):
        one = self.invoke("First task", "--reuse", "smoke")
        two = self.invoke("Second task", "--reuse", "smoke")
        other = self.invoke("Third task", "--reuse", "other")
        fresh = self.invoke("Standalone")
        fresh_two = self.invoke("Standalone")
        self.assertEqual(one["session_id"], two["session_id"])
        self.assertEqual(len({one["session_id"], other["session_id"], fresh["session_id"], fresh_two["session_id"]}), 4)
        self.assertEqual(store.load(cwd=self.home)["id"], fresh_two["session_id"])
        _, wrapped, nonce = self.gateway.sends[0]
        self.assertTrue(wrapped.startswith("First task\n"))
        self.assertIn(cli.marker(nonce), wrapped)

    def test_pending_retry_observes_the_original_send(self):
        with patch.object(cli.Conversation, "observe", side_effect=cli.GrokError("still waiting")):
            original = self.invoke("Same request", "--reuse", "smoke", status=1)
        retried = self.invoke("Same request", "--reuse", "smoke")
        self.assertEqual(original["session_id"], retried["session_id"])
        self.assertEqual(retried["result"], "Reply 1")
        self.assertEqual(len(self.gateway.sends), 1)

    def test_new_request_returns_only_its_own_reply_after_a_pending_turn(self):
        with patch.object(cli.Conversation, "observe", side_effect=cli.GrokError("still waiting")):
            self.invoke("Earlier task", "--reuse", "smoke", status=1)
        new = self.invoke("Next task", "--reuse", "smoke")
        self.assertEqual(new["result"], "Reply 2")
        self.assertEqual(len(self.gateway.creations), 1)

    def test_busy_name_cannot_create_a_duplicate(self):
        with store.named_lease("smoke", str(self.home), cli.where.CLOUD, None, False, None):
            result = self.invoke("Concurrent task", "--reuse", "smoke", status=1)
        self.assertIn("already in use", result["result"])
        self.assertFalse(self.gateway.creations)

    def test_only_confirmed_deletion_replaces_an_idle_bot(self):
        previous = self.invoke("First", "--reuse", "smoke")
        self.gateway.status_failure = cli.GrokError("Gateway temporarily unavailable")
        self.invoke("Second", "--reuse", "smoke", status=1)
        self.assertEqual(len(self.gateway.creations), 1)
        self.gateway.status_failure = None
        del self.gateway.bots[previous["session_id"]]
        replacement = self.invoke("Second", "--reuse", "smoke")
        self.assertNotEqual(previous["session_id"], replacement["session_id"])
        self.assertEqual(len(self.gateway.creations), 2)

    def test_starployment_recognizes_two_separate_jobs_across_scratch_directories(self):
        parent = self.home / "Library" / "Application Support" / "Starployment" / "agent_scratch"
        first, second = parent / "run-a", parent / "run-b"
        first.mkdir(parents=True)
        second.mkdir()
        health = "Reply with exactly one word: ready. Do not use any tools."
        batch = ('Classify each email for a job seeker\'s application tracker. Stages:\n- interview: invitation\n'
                 'Reply with JSON only: {"results": []}\n\n[0] FROM: example.test\nSUBJECT: Interview\nBODY: ')
        health_one = self.invoke(health, cwd=first)
        health_two = self.invoke(health, cwd=second)
        inbox_one = self.invoke(batch + "Thursday", cwd=first)
        inbox_two = self.invoke(batch + "Friday", cwd=second)
        unrelated = self.invoke("Other cloud task", cwd=second)
        self.assertEqual(health_one["session_id"], health_two["session_id"])
        self.assertEqual(inbox_one["session_id"], inbox_two["session_id"])
        self.assertEqual(len({health_one["session_id"], inbox_one["session_id"], unrelated["session_id"]}), 3)
        self.assertEqual(self.gateway.creations[:2], ["CLI · Starployment Connection Test", "CLI · Starployment Inbox"])
        for _, prompt, _ in self.gateway.sends[:4]:
            self.assertTrue(prompt.startswith("Use only the input in this message. Do not use tools."))
            self.assertNotIn("CLI instructions:", prompt)
        self.assertNotIn("Thursday", self.gateway.sends[3][1])
