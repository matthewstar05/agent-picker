import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import grokbot as cli
import grokbot_bots as bots
import grokbot_gateway as gateway
import grokbot_sessions as sessions
from star_input import visible_width

BOT = "f44b012d-e4ad-498f-bf2b-5365a6c25d86"
MACHINE = {"machineId": "local", "label": "test.local", "connected": True, "localToolPermission": "ask"}


class FakeGateway:
    def __init__(self, title="Phone call setup"):
        self.entries, self.sent, self.created, self.renamed = [], [], [], []
        self.title, self.temporal_agents = title, set()

    def create(self, name, description):
        self.created.append(name)
        return {"id": BOT, "name": name}

    def agent(self, ident):
        return {"id": ident, "isRunningTurn": False, "isRunning": False, "isComposingMessage": False}

    def transcript(self, ident):
        return list(self.entries)

    def history(self, ident):
        return list(self.entries)

    def send(self, ident, prompt, nonce, machine=None):
        self.sent.append(prompt)
        n = len(self.sent)
        tag = "\n<!-- grokbot-title: " + self.title + " -->" if self.title else ""
        self.entries += [{"kind": "message", "id": f"root{n}", "role": "user", "clientNonce": nonce, "requestId": f"run{n}",
                          "text": prompt},
                         {"kind": "send-message", "id": f"answer{n}", "requestId": f"run{n}",
                          "message": {"type": "text", "content": "Your number is ready." + tag + "\n" + cli.marker(nonce)}}]

    def rename(self, ident, name):
        self.renamed.append((ident, name))
        return True

    def usage_events(self, ident, since):
        return []

    def machines(self):
        return [MACHINE]


class TitleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        env = patch.dict(os.environ, AGENT_PICKER_STATE_HOME=str(self.root / "state"), HERDR_ENV="")
        env.start()
        self.addCleanup(env.stop)
        week = patch.object(cli, "file_by_week")
        week.start()
        self.addCleanup(week.stop)
        self.gateway = FakeGateway()

    def turn(self, text, session=None):
        c = cli.Conversation(self.gateway, cli.Output("json"), self.root, MACHINE, session, timeout=5, poll=0)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            c.turn(text)
        return c, json.loads(out.getvalue())

    def test_a_new_bot_is_named_from_the_task_then_titled_by_its_reply(self):
        c, result = self.turn("Can you set up a phone number for my business calls")
        self.assertEqual(self.gateway.created, ["CLI · Can you set up a phone number for my…"])
        self.assertIn("grokbot-title", self.gateway.sent[0])
        self.assertEqual(result["result"], "Your number is ready.")      # the marker is never shown
        self.assertEqual(self.gateway.renamed, [(BOT, "CLI · Phone call setup")])
        saved = sessions.load(BOT)
        self.assertEqual(saved["title"], "Phone call setup")
        self.assertEqual(saved["messages"][-1]["assistant"], "Your number is ready.")
        # The same title again is not renamed twice; a new one is.
        self.turn("Thanks", saved)
        self.assertEqual(len(self.gateway.renamed), 1)
        self.gateway.title = "Phone call forwarding"
        self.turn("Now forward it to my cell", sessions.load(BOT))
        self.assertEqual(self.gateway.renamed[-1], (BOT, "CLI · Phone call forwarding"))

    def test_a_bot_named_in_bots_keeps_its_name_after_replies(self):
        self.turn("Can you set up a phone number for my business calls")
        saved = sessions.load(BOT)
        saved.update(title="My phone line", named=True)
        sessions.save(saved)
        self.gateway.title = "Phone call forwarding"
        self.turn("Now forward it to my cell", saved)
        self.assertEqual(len(self.gateway.renamed), 1)              # only the first, automatic name
        self.assertEqual(sessions.load(BOT)["title"], "My phone line")

    def test_a_name_given_in_bots_reaches_the_open_conversation(self):
        sessions.save({"id": BOT, "cwd": str(self.root), "title": "Old", "named": True})
        live = {"id": BOT, "title": "Auto title"}
        cli.keep_name(live)
        self.assertEqual((live["title"], live["named"]), ("Old", True))
        unnamed = {"id": "33333333-3333-4333-8333-333333333333", "title": "Auto"}
        cli.keep_name(unnamed)                                      # never saved: left as it is
        self.assertEqual(unnamed, {"id": "33333333-3333-4333-8333-333333333333", "title": "Auto"})

    def test_a_failed_rename_never_fails_the_turn(self):
        def broken(ident, name):
            raise gateway.GrokError("nope")
        self.gateway.rename = broken
        _, result = self.turn("Set up a phone number")
        self.assertEqual(result["result"], "Your number is ready.")

    def test_reply_title_is_cleaned_for_a_sidebar_name(self):
        self.assertEqual(cli.reply_title('x <!-- grokbot-title: "phone call inquiry." -->'), "Phone call inquiry")
        self.assertEqual(cli.reply_title("<!-- grokbot-title: CLI · Deploy -->"), "Deploy")
        self.assertIsNone(cli.reply_title("<!-- grokbot-title: ... -->"))
        self.assertIsNone(cli.reply_title("no title here"))
        self.assertLessEqual(len(cli.reply_title("<!-- grokbot-title: " + "word " * 40 + "-->")), cli.TITLE_CELLS)

    def test_history_shows_what_was_said_without_cli_instructions_or_markers(self):
        self.turn("Set up a phone number")
        self.gateway.entries.append({"kind": "message", "id": "app", "role": "user", "text": "Typed in the app"})
        out = io.StringIO()
        log = cli.show_history(self.gateway, sessions.load(BOT), out=out)
        self.assertEqual(log, [("user", "Set up a phone number"), ("bot", "Your number is ready."),
                               ("user", "Typed in the app")])
        text = out.getvalue()
        self.assertNotIn("CLI instructions", text)
        self.assertNotIn("<!--", text)

    def test_history_falls_back_to_saved_turns_when_grok_bot_is_unreachable(self):
        self.turn("Set up a phone number")
        del self.gateway.entries[:]
        self.gateway.history = None     # not callable: an older gateway
        log = cli.show_history(self.gateway, sessions.load(BOT), out=io.StringIO())
        self.assertEqual(log, [("user", "Set up a phone number"), ("bot", "Your number is ready.")])

    def test_resumed_line_names_the_bot_and_is_centered(self):
        line = cli.resumed_line({"id": BOT, "title": "Phone call setup", "cwd": str(self.root)}, width=61, color=False)
        self.assertEqual(line.strip(), "Resumed - Phone call setup")
        self.assertEqual(len(line) - len(line.lstrip()), (60 - len("Resumed - Phone call setup")) // 2)
        narrow = cli.resumed_line({"id": BOT, "title": "A very long title " * 5, "cwd": "/"}, width=30, color=False)
        self.assertLessEqual(visible_width(narrow), 29)
        self.assertTrue(narrow.startswith("Resumed - "))


class PickerTitleTests(unittest.TestCase):
    def test_title_is_the_subject_and_is_searchable_and_sortable(self):
        rows = [{"id": "1", "cwd": "/w", "title": "Phone call setup", "messages": [{"user": "help"}]},
                {"id": "2", "cwd": "/w", "messages": [{"user": "Add a dark mode"}]}]
        self.assertEqual(bots.subject(rows[0]), "Phone call setup")
        self.assertEqual([row["id"] for row in bots.matches(rows, "phone")], ["1"])
        view = bots.View()
        self.assertEqual([row["id"] for row in view.shown(rows)], ["1", "2"])
        view.by_name = True
        self.assertEqual([row["id"] for row in view.shown(rows)], ["2", "1"])
        self.assertIn("A–Z", bots.render(rows, view, 80, 20, now=0, color=False)[0])


class GatewayTitleTests(unittest.TestCase):
    def test_rename_sends_the_app_profile_and_keeps_a_name_given_in_the_app(self):
        calls = []

        def request(url, body, headers):
            method = url.rsplit("/", 1)[-1]
            calls.append((method, body))
            if method == "EnsureSandBox":
                return {"gatewayUrl": "https://box.cursor.sh", "gatewayToken": "t"}
            if method == "listAgents":
                return {"agents": [{"id": "a", "name": "CLI · ms-web", "description": "d", "avatarShape": "gem"},
                                   {"id": "b", "name": "My phone bot", "description": "d"}]}
            return {}
        g = gateway.Gateway(token="account", request=request)
        self.assertTrue(g.rename("a", "CLI · Phone call setup"))
        self.assertEqual(calls[-1], ("updateAgent", {"id": "a", "profile": {"name": "CLI · Phone call setup",
                                                                             "description": "d", "avatarShape": "gem"},
                                                     "editedFields": ["name"]}))
        self.assertFalse(g.rename("b", "CLI · Phone call setup"))
        self.assertNotEqual(calls[-1][0], "updateAgent")
        self.assertTrue(g.rename("b", "CLI · Mine", force=True))      # the user renaming it from /bots
        self.assertEqual(calls[-1][1]["profile"]["name"], "CLI · Mine")
        with self.assertRaises(gateway.GrokError):
            g.rename("gone", "CLI · Mine", force=True)
        g.temporal_agents.add("t1")
        g.rename("t1", "CLI · Phone call setup")
        self.assertEqual(calls[-1], ("UpdateGrokBotAgent", {"id": "t1", "name": "CLI · Phone call setup", "partialUpdate": True}))

    def test_history_pages_back_with_before_seq(self):
        pages = []

        def request(url, body, headers):
            method = url.rsplit("/", 1)[-1]
            if method == "EnsureSandBox":
                return {"gatewayUrl": "https://box.cursor.sh", "gatewayToken": "t"}
            pages.append(body.get("beforeSeq"))
            top = body.get("beforeSeq", 451)
            seqs = range(max(1, top - gateway.TRANSCRIPT_TAIL), top)
            return {"entries": [{"id": str(n), "seq": n} for n in seqs]}
        entries = gateway.Gateway(token="account", request=request).history("a")
        self.assertEqual(pages, [None, 251, 51])
        self.assertEqual([e["seq"] for e in entries], list(range(1, 451)))


if __name__ == "__main__":
    unittest.main()
