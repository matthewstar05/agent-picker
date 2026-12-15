"""A CLI reopened while the last one is still closing takes the conversation over
instead of giving up on a turn the bot is still running."""

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import grokbot
import grokbot_gateway as gateway
import grokbot_sessions as sessions

BOT = "f44b012d-e4ad-498f-bf2b-5365a6c25d86"


class LeaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = mock.patch.dict(os.environ, AGENT_PICKER_STATE_HOME=str(Path(temp.name) / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.session = {"id": BOT}

    def hold(self):
        """Hold the lease on another thread (flock is per open file, like another CLI's)
        until the returned event is set."""
        taken, let_go = threading.Event(), threading.Event()

        def run():
            with sessions.lease(self.session):
                taken.set()
                let_go.wait(5)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        taken.wait(5)
        self.addCleanup(thread.join, 5)
        self.addCleanup(let_go.set)
        return let_go

    def test_waits_until_the_other_cli_lets_go(self):
        let_go, tries = self.hold(), []

        def wait():
            tries.append(1)
            if len(tries) == 3:
                let_go.set()
            threading.Event().wait(0.05)
            return True
        with sessions.lease(self.session, wait):
            pass
        self.assertGreaterEqual(len(tries), 3)

    def test_gives_up_when_wait_says_so(self):
        self.hold()
        with self.assertRaisesRegex(gateway.GrokError, "another CLI"):
            with sessions.lease(self.session, lambda: False):
                self.fail("took a held conversation")
        with self.assertRaisesRegex(gateway.GrokError, "another CLI"):
            with sessions.lease(self.session):
                self.fail("took a held conversation")


class LeaseWaitTests(unittest.TestCase):
    def conversation(self, interactive=True):
        output = grokbot.Output(interactive=interactive)
        output.event = mock.Mock()
        c = grokbot.Conversation(mock.Mock(), output, ".", session={"id": BOT})
        c.wait, c.report, c.show_activity = mock.Mock(), mock.Mock(), mock.Mock()
        return c

    def run_wait(self, c, patient, times):
        wait = c.lease_wait(patient)
        with mock.patch.object(grokbot.time, "monotonic", side_effect=times):
            return [wait() for _ in range(len(times) - 1)]

    def test_a_resumed_turn_waits_as_long_as_it_takes_and_shows_the_bot_meanwhile(self):
        c = self.conversation()
        # The first try starts the clock; each later one reads it once.
        self.assertEqual(self.run_wait(c, True, [0, 0, 1, 3, 60, 600]), [True] * 5)
        c.output.event.assert_called_once()
        self.assertIn("takes over watching", c.output.event.call_args[0][0]["text"])
        c.report.assert_called_once_with("working")
        self.assertEqual(c.show_activity.call_count, 5)

    def test_a_new_prompt_waits_only_the_grace_period(self):
        c = self.conversation()
        grace = grokbot.LEASE_GRACE
        self.assertEqual(self.run_wait(c, False, [0, 0, 1, grace - 1, grace]), [True, True, True, False])
        self.assertEqual([call.args for call in c.report.call_args_list], [("working",), ("idle",)])

    def test_a_quick_handover_says_nothing(self):
        c = self.conversation()
        self.assertEqual(self.run_wait(c, True, [0, 0, 0.5]), [True, True])
        c.output.event.assert_not_called()
        c.report.assert_not_called()

    def test_turn_is_patient_only_when_resuming_interactively(self):
        def lease(session, wait=None):
            raise gateway.GrokError("stop here")
        for interactive, text, patient in ((True, None, True), (True, "next task", False), (False, None, False)):
            c = self.conversation(interactive)
            c.ensure_session = mock.Mock()
            with mock.patch.object(grokbot.store, "lease", side_effect=lease), \
                    mock.patch.object(c, "lease_wait", wraps=c.lease_wait) as made:
                with self.assertRaises(gateway.GrokError):
                    c.turn(text)
            made.assert_called_once_with(patient)


if __name__ == "__main__":
    unittest.main()
