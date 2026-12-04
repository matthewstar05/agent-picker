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
import grokbot_bots as bots
import grokbot_gateway as gateway
import grokbot_screen as screen
import grokbot_sessions as sessions

IDS = ["11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"]


class FakeTerminal:
    def __init__(self, keys):
        self.keys = list(keys)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read_key(self):
        return self.keys.pop(0)


class FakeGateway:
    def __init__(self, fail=False):
        self.deleted, self.fail, self.temporal_agents = [], fail, set()

    def delete(self, ident):
        if self.fail:
            raise gateway.GrokError("Grok Bot refused to delete this bot.")
        self.deleted.append(ident)


class ManageMenuTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        env = patch.dict(os.environ, AGENT_PICKER_STATE_HOME=str(self.root / "state"), HERDR_ENV="")
        env.start()
        self.addCleanup(env.stop)
        for stamp, (ident, task) in enumerate(zip(IDS, ["Phone call setup", "Calendar sync"])):
            folder = self.root / ("w" + str(stamp))
            folder.mkdir()
            sessions.save({"id": ident, "cwd": str(folder), "machine": "local", "messages": [{"user": task}],
                           "pending": None})
        self.rows = sorted(sessions.sessions(), key=lambda row: row["id"])   # 111 first

    def pick(self, keys, gateway=None):
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(keys)):
            return bots.pick("", self.rows, out=io.StringIO(), gateway=gateway)

    def view_ids(self, show_hidden=False):
        view = bots.View(hidden=bots.hidden_ids())
        view.show_hidden = show_hidden
        return [row["id"] for row in view.shown(self.rows)]

    def test_left_hides_the_bot_and_the_hidden_list_unhides_it(self):
        with patch.object(bots, "Live", side_effect=AssertionError):   # no gateway reads for hiding
            self.assertIsNone(self.pick(["left", "down", "down", "\r", "right"]))
        self.assertEqual(bots.hidden_ids(), {IDS[0]})
        self.assertEqual(self.view_ids(), [IDS[1]])
        self.assertEqual(self.view_ids(show_hidden=True), [IDS[0]])
        # ← Show hidden bots, then ← Unhide on the one hidden bot.
        self.assertIsNone(self.pick(["left", "down", "down", "down", "\r", "left", "\r", "right"]))
        self.assertEqual(bots.hidden_ids(), set())
        self.assertEqual(self.view_ids(), IDS)

    def test_delete_asks_first_then_deletes_in_grok_bot_and_here(self):
        fake = FakeGateway()
        named = sessions.directory().parent / "named"
        named.mkdir()
        sessions.write_json(named / "binding.json", IDS[0])
        # Enter on Delete only asks; Esc cancels.
        self.pick(["left", "down", "\r", "esc", "right"], fake)
        self.assertEqual(fake.deleted, [])
        self.pick(["left", "down", "\r", "\r", "right"], fake)
        self.assertEqual(fake.deleted, [IDS[0]])
        self.assertEqual([row["id"] for row in sessions.sessions()], [IDS[1]])
        self.assertEqual([row["id"] for row in self.rows], [IDS[1]])
        self.assertFalse((named / "binding.json").exists())     # its --reuse name starts fresh

    def test_a_refused_delete_keeps_the_bot_and_says_so(self):
        view = bots.View()
        first = self.rows[0]
        notice = bots.act(view, self.rows, first, "delete", FakeGateway(fail=True))
        self.assertTrue(notice.startswith("Deleting: "))
        self.assertNotIn(first, self.rows)          # gone from the list while Grok Bot is asked
        self.assertTrue(bots.settle(view, wait=5))
        self.assertTrue(view.notice.startswith("Not deleted: Phone call setup: "), view.notice)
        self.assertEqual(self.rows[0], first)       # back where it was
        self.assertEqual(len(sessions.sessions()), 2)

    def test_delete_does_not_hold_up_the_picker(self):
        import threading
        release = threading.Event()

        class Slow(FakeGateway):
            def delete(self, ident):
                release.wait(5)
                super().delete(ident)
        fake, view = Slow(), bots.View()
        bots.act(view, self.rows, self.rows[0], "delete", fake)
        self.assertEqual(([row["id"] for row in self.rows], fake.deleted), ([IDS[1]], []))
        self.assertFalse(bots.settle(view))         # still under way: nothing to report yet
        release.set()
        self.assertTrue(bots.settle(view, wait=5))
        self.assertEqual((view.notice, fake.deleted), ("Deleted: Phone call setup", [IDS[0]]))
        self.assertEqual([row["id"] for row in sessions.sessions()], [IDS[1]])

    def test_rename_names_the_bot_here_and_in_grok_bot(self):
        class Renaming(FakeGateway):
            renamed = []

            def rename(self, ident, name, force=False):
                self.renamed.append((ident, name, force))
                return True
        fake = Renaming()
        before = sessions.load(IDS[0])["updated"]
        # ← Rename starts from the current name: clear it, type a new one, Enter.
        self.pick(["left", "\r", "\x15", *"Taxes", "\x7f", *"s 2026", "\r", "right"], fake)
        self.assertEqual(fake.renamed, [(IDS[0], "CLI · Taxes 2026", True)])
        stored = sessions.load(IDS[0])
        self.assertEqual((stored["title"], stored["named"]), ("Taxes 2026", True))
        self.assertEqual(stored["updated"], before)             # renaming does not make it newest
        self.assertEqual(bots.subject(stored), "Taxes 2026")
        # Esc cancels, and an empty name changes nothing.
        self.pick(["left", "\r", "x", "esc", "right"], fake)
        self.pick(["left", "\r", "\x15", "\r", "right"], fake)
        self.assertEqual(len(fake.renamed), 1)
        self.assertEqual(sessions.load(IDS[0])["title"], "Taxes 2026")

    def test_rename_shows_the_typed_name(self):
        view = bots.View()
        view.menu = {"index": 0, "confirm": False, "rename": "Phone calls"}
        text = "\n".join(bots.render(self.rows, view, 40, 20, now=0, color=False))
        self.assertIn("New name: Phone calls", text)
        self.assertIn("ctrl+u clear", text)
        self.assertIn("enter save", text)

    def test_a_rename_grok_bot_refuses_is_still_kept_here(self):
        class Failing(FakeGateway):
            def rename(self, ident, name, force=False):
                raise gateway.GrokError("offline")
        view = bots.View()
        bots.rename(view, self.rows[0], "Offline name", Failing())
        bots.settle(view, wait=5)
        self.assertEqual(view.notice, "Renamed here, not in Grok Bot: offline")
        self.assertEqual(sessions.load(IDS[0])["title"], "Offline name")

    def test_menu_replaces_the_details_and_fits_the_width(self):
        view = bots.View()
        view.menu = {"index": 0, "confirm": False}
        lines = bots.render(self.rows, view, 40, 20, now=0, color=False)
        text = "\n".join(lines)
        self.assertIn("Delete (also in Grok Bot)", text)
        self.assertIn("Show hidden bots (0)", text)
        self.assertTrue(all(len(line) <= 40 for line in lines))
        view.menu["confirm"] = True
        self.assertIn("cannot be undone", "\n".join(bots.render(self.rows, view, 80, 20, now=0, color=False)))


class GatewayDeleteTests(unittest.TestCase):
    def test_delete_uses_the_app_calls(self):
        calls = []

        def request(url, body, headers):
            method = url.rsplit("/", 1)[-1]
            calls.append((method, body))
            if method == "EnsureSandBox":
                return {"gatewayUrl": "https://box.cursor.sh", "gatewayToken": "t"}
            if method == "deleteAgents" and body["ids"] == ["refused"]:
                return {"refusedAgentIds": ["refused"]}
            return {}
        g = gateway.Gateway(token="account", request=request)
        g.sleep = lambda seconds: None
        g.delete("a")
        self.assertEqual(calls[-1], ("deleteAgents", {"ids": ["a"]}))
        with self.assertRaises(gateway.GrokError):
            g.delete("refused")
        self.assertEqual(sum(1 for call in calls if call == ("deleteAgents", {"ids": ["refused"]})),
                         len(gateway.DELETE_RETRIES) + 1)
        g.temporal_agents.add("t")
        g.delete("t")
        self.assertEqual(calls[-1], ("DeleteGrokBotAgent", {"id": "t"}))


class GatewayDeleteRetryTests(unittest.TestCase):
    def test_a_refused_delete_is_asked_again_until_the_box_takes_it(self):
        answers, waits = [{"refusedAgentIds": ["b"]}, {"refusedAgentIds": ["b"]}, {"transcript": []}], []

        def request(url, body, headers):
            if url.endswith("/EnsureSandBox"):
                return {"gatewayUrl": "https://box.cursor.sh", "gatewayToken": "t"}
            return answers.pop(0)
        g = gateway.Gateway(token="account", request=request)
        g.sleep = waits.append
        g.delete("b")
        self.assertEqual((answers, waits), ([], [1, 2]))


class ScreenTests(unittest.TestCase):
    def test_a_resize_redraws_everything_at_the_new_width(self):
        s = screen.Screen()
        s.start()
        out = io.StringIO()
        s.write(lambda width: "w=%d\n" % width, out=out)
        recorder = screen.Recorder(out, s)
        recorder.write("\x1b]2;title\x07plain line\n")        # a window title is not content
        s.reading = True
        recorder.write("\x1b[3Abox drawing")                   # the box redraws itself
        s.reading = False
        with patch.object(screen.Screen, "columns", staticmethod(lambda: 42)):
            replay = io.StringIO()
            s.replay(replay)
        self.assertEqual(replay.getvalue(), screen.CLEAR + "w=42\r\nplain line\r\n")

    def test_full_screen_views_like_the_picker_are_never_kept(self):
        s = screen.Screen()
        s.start()
        recorder = screen.Recorder(io.StringIO(), s)
        recorder.write("before\n\x1b[?1049h\x1b[?25l")
        recorder.write("\x1b[H› ● can you call people?\r\n")       # a picker frame
        recorder.write("\x1b[?25h\x1b[?1049lafter\n")
        self.assertEqual("".join(s.items), "before\nafter\n")
        self.assertFalse(s.alternate)

    def test_a_resize_while_the_box_was_closed_is_caught_up(self):
        s = screen.Screen()
        s.start()
        with patch.object(screen.Screen, "columns", staticmethod(lambda: 80)):
            s.write(lambda width: "card %d\n" % width, out=io.StringIO())
            self.assertFalse(s.stale())
        with patch.object(screen.Screen, "columns", staticmethod(lambda: 50)):
            self.assertTrue(s.stale())      # resized in /bots: the next read redraws
            s.replay(io.StringIO())
            self.assertFalse(s.stale())

    def test_screen_keeps_nothing_until_started(self):
        s = screen.Screen()
        s.write("x", out=io.StringIO())
        self.assertEqual(s.items, [])


if __name__ == "__main__":
    unittest.main()
