"""The interactive CLI's working line names what the bot is doing, as the Grok Bot app does."""

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import grokbot
import grokbot_gateway as gateway
from grokbot_ui import CursorInput, activity_label


def statuses(live):
    return {"statuses": [{"agentId": "bot", "isRunning": True, **({"live": live} if live is not None else {})}]}


class ActivityLabelTests(unittest.TestCase):
    def test_set_status_is_the_bots_own_words(self):
        self.assertEqual(activity_label({"kind": "tool", "tool": "SetStatus", "detail": "planning the final prep"}),
                         "Planning the final prep")
        self.assertEqual(activity_label({"kind": "tool", "tool": "SetStatus", "detail": "is  reading\nCanvas"}),
                         "Reading Canvas")
        self.assertEqual(activity_label({"kind": "tool", "tool": "SetStatus", "detail": "\x1b[2Jx"}), "[2Jx")
        self.assertEqual(activity_label({"kind": "tool", "tool": "SetStatus"}), "Working")

    def test_other_activities_use_the_apps_fixed_labels(self):
        self.assertEqual(activity_label({"kind": "thinking"}), "Thinking")
        self.assertEqual(activity_label({"kind": "tool", "tool": "Shell"}), "Running commands")
        self.assertEqual(activity_label({"kind": "tool", "tool": "Shell", "detail": "notes.md"}), "Drafting the file")
        self.assertEqual(activity_label({"kind": "tool", "tool": "WebSearch"}), "Searching the web")
        self.assertEqual(activity_label({"kind": "tool", "tool": "browser_click"}), "Browsing the web")
        self.assertEqual(activity_label({"kind": "tool", "tool": "Task", "target": "computerUse"}), "On its computer")
        self.assertEqual(activity_label({"kind": "tool", "tool": "SomethingNew"}), "Working")
        self.assertIsNone(activity_label(None))
        self.assertIsNone(activity_label({"kind": "idle"}))


class GatewayActivityTests(unittest.TestCase):
    def gateway(self, answers):
        calls = []

        def request(url, body, headers):
            method = url.rsplit("/", 1)[-1]
            calls.append(method)
            return answers[method]

        gw = gateway.Gateway(token="account", request=request)
        gw.temporal_agents.add("bot")
        return gw, calls

    def test_the_bots_own_activity(self):
        act = {"kind": "tool", "tool": "SetStatus", "detail": "planning the final prep"}
        gw, calls = self.gateway({"ListGrokBotAgentStatuses": statuses({"activity": act})})
        self.assertEqual(gw.activity("bot"), act)
        self.assertEqual(calls, ["ListGrokBotAgentStatuses"])

    def test_a_running_subagents_activity_when_the_bot_waits_on_it(self):
        gw, calls = self.gateway({
            "ListGrokBotAgentStatuses": statuses({"hasRunningSubagents": True}),
            "ListGrokBotSubagents": {"subagents": [
                {"subagentId": "a", "activity": {"kind": "tool", "tool": "Shell"}, "activityAtMs": "100"},
                {"subagentId": "b", "activity": {"kind": "thinking"}, "activityAtMs": "200"},
                {"subagentId": "c", "activityAtMs": "300"}]}})
        self.assertEqual(gw.activity("bot"), {"kind": "thinking"})
        self.assertEqual(calls, ["ListGrokBotAgentStatuses", "ListGrokBotSubagents"])

    def test_nothing_to_show(self):
        gw, calls = self.gateway({"ListGrokBotAgentStatuses": statuses({"activity": {"kind": "other"}})})
        self.assertIsNone(gw.activity("bot"))
        self.assertEqual(calls, ["ListGrokBotAgentStatuses"])
        gw, _ = self.gateway({"ListGrokBotAgentStatuses": statuses(None)})
        self.assertIsNone(gw.activity("bot"))
        gw, calls = self.gateway({})
        self.assertIsNone(gw.activity("sandbox-bot"))
        self.assertEqual(calls, [])


class WorkingLineTests(unittest.TestCase):
    def editor(self, status=None, badge=None):
        editor = CursorInput([])
        editor.working, editor.status, editor.badge = time.monotonic(), status, badge
        editor.fg = lambda name, text, bold=False: text
        return editor

    def plain(self, line):
        import re
        return re.sub(r"\x1b\[[0-9;]*m", "", line)

    def test_label_replaces_working(self):
        self.assertTrue(self.plain(self.editor().working_line(80)).startswith("• Working (0s • esc to interrupt)"))
        line = self.plain(self.editor("Planning the final prep").working_line(80))
        self.assertTrue(line.startswith("• Planning the final prep (0s • esc to interrupt)"))

    def test_a_long_label_fits_the_pane(self):
        line = self.plain(self.editor("Reading " + "every Canvas announcement " * 6).working_line(60))
        self.assertLessEqual(len(line), 59)
        self.assertTrue(line.endswith("esc to interrupt)"))


class ConversationActivityTests(unittest.TestCase):
    def test_looks_at_most_every_two_seconds_and_ignores_failures(self):
        output = grokbot.Output(interactive=True)
        shown = []
        output.status = shown.append
        gw = mock.Mock()
        gw.activity.side_effect = [{"kind": "thinking"}, RuntimeError("offline"), {"kind": "tool", "tool": "Shell"}]
        conversation = grokbot.Conversation(gw, output, ".", session={"id": "bot"})
        clock = iter([100.0, 100.0, 101.0, 102.5, 102.5, 105.0, 105.0])
        with mock.patch.object(grokbot.time, "monotonic", side_effect=lambda: next(clock)):
            for _ in range(4):
                conversation.show_activity()
        self.assertEqual(shown, ["Thinking", "Running commands"])
        self.assertEqual(gw.activity.call_count, 3)

    def test_nothing_is_asked_without_a_working_line(self):
        gw = mock.Mock()
        grokbot.Conversation(gw, grokbot.Output(), ".", session={"id": "bot"}).show_activity()
        gw.activity.assert_not_called()


if __name__ == "__main__":
    unittest.main()
