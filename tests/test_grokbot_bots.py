import contextlib
import io
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import grokbot as cli
import grokbot_bots as bots
import grokbot_sessions as sessions
from star_input import visible_width

IDS = ["11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222",
       "33333333-3333-4333-8333-333333333333", "44444444-4444-4444-8444-444444444444",
       "55555555-5555-4555-8555-555555555555"]


class FakeTerminal:
    def __init__(self, keys):
        self.keys = list(keys)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read_key(self):
        return self.keys.pop(0)


class GrokBotBotsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        env = patch.dict(os.environ, AGENT_PICKER_STATE_HOME=str(self.root / "state"), HERDR_ENV="")
        env.start()
        self.addCleanup(env.stop)
        self.home = self.root / "star"
        folders = {"job": self.root / "JOB", "web": self.root / "site", "home": self.home,
                   "run": self.root / "scratch" / "run-7zvd58ls", "gone": self.root / "deleted"}
        for name, folder in folders.items():
            if name != "gone":
                folder.mkdir(parents=True)
        rows = [("job", "Fix the resume tests"), ("web", "Deploy the landing page"), ("home", "Reply with exactly the word OK and nothing else."),
                ("run", '{"results": []}'), ("gone", "Old smoke test")]
        for stamp, (ident, (name, task)) in enumerate(zip(IDS, rows)):
            sessions.save({"id": ident, "cwd": str(folders[name]), "machine": "local", "where": "local",
                           "messages": [{"user": task, "assistant": "Done: " + task}], "pending": None})
            path = sessions.directory() / (ident + ".json")
            row = sessions.load(ident)
            row["updated"] = 1000 + stamp
            sessions.write_json(path, row)

    def test_smoke_tests_run_and_deleted_folders_are_left_out_newest_first(self):
        rows = bots.browsable()
        self.assertEqual([bots.title(row) for row in rows], ["site", "JOB"])

    def test_the_users_own_bots_from_the_home_folder_are_listed(self):
        ident = "66666666-6666-4666-8666-666666666666"
        sessions.save({"id": ident, "cwd": str(self.home), "machine": "local", "where": "local",
                       "title": "Vercel setup", "pending": None,
                       "messages": [{"user": "Set up Vercel for me.", "assistant": "Vercel works now."}]})
        rows = bots.browsable()
        self.assertEqual([row["id"] for row in rows][:1], [ident])
        self.assertEqual(bots.subject(rows[0]), "Vercel setup")

    def test_only_one_line_fixed_reply_prompts_count_as_smoke_tests(self):
        def row(*prompts):
            return {"cwd": str(self.home), "messages": [{"user": p, "assistant": "ok"} for p in prompts]}
        for prompt in ("Reply with JSON only: {\"ok\": true}", "reply with just: ok",
                       "Reply with exactly one word: ready. Do not use any tools."):
            self.assertTrue(bots.hidden(row(prompt)), prompt)
        self.assertTrue(bots.hidden({"cwd": str(self.home), "pending": {"text": "Reply with exactly OK"}}))
        goal = row("[Goal] Reply with exactly the word ready, then finish.", "[Goal, step 2] keep going")
        self.assertTrue(bots.hidden(dict(goal, goal={"text": "Reply with exactly the word ready, then finish."})))
        self.assertFalse(bots.hidden(dict(row("[Goal] ship it"), goal={"text": "Ship the site"})))
        for kept in (row("Reply with exactly OK", "now fix the build"), row("reply to my landlord's email"),
                     row("test"), row("Add my Rec shifts")):
            self.assertFalse(bots.hidden(kept))

    def test_search_matches_folder_and_task(self):
        rows = bots.browsable()
        self.assertEqual([bots.title(row) for row in bots.matches(rows, "landing")], ["site"])
        self.assertEqual([bots.title(row) for row in bots.matches(rows, "job")], ["JOB"])
        self.assertEqual(bots.matches(rows, "zzzz"), [])

    def test_render_fits_the_width_and_keeps_the_selection_on_screen(self):
        rows = [dict(row, id=str(n)) for n in range(20) for row in bots.browsable()]
        view = bots.View()
        view.index = 30
        lines = bots.render(rows, view, 40, 16, now=2000)
        self.assertEqual(len(lines), 16)
        self.assertTrue(all(visible_width(line) <= 40 for line in lines))
        self.assertEqual(sum("› ●" in line for line in lines), 1)
        self.assertIn("Grok Bot command center", lines[0])
        self.assertIn("All 40", lines[1])

    def test_a_narrow_pane_wraps_the_tabs_instead_of_dropping_them(self):
        rows = bots.browsable()
        lines = bots.render(rows, bots.View(), 44, 20, now=2000, color=False)
        self.assertTrue(all(visible_width(line) <= 44 for line in lines))
        tabs = " ".join(lines[1:3])
        for name in ("All 2", "Working 0", "Ready 0", "Local 2", "Cloud 0"):
            self.assertIn(name, tabs)

    def test_one_newest_first_list_by_default_and_f_filters_by_folder(self):
        rows = bots.browsable()
        older = dict(rows[0], id="66666666-6666-4666-8666-666666666666", updated=500)
        rows = [rows[0], rows[1], older]          # site, JOB, then an older site bot
        view = bots.View()
        self.assertEqual([row["id"] for row in view.shown(rows)], [IDS[1], IDS[0], older["id"]])
        flat = bots.render(rows, view, 80, 24, now=2000, color=False)
        self.assertIn("Folder: All folders", flat[0])
        self.assertNotIn(bots.shorten(self.root / "site") + "  2", flat)
        view.cycle_folder(rows, 1)
        self.assertEqual([row["id"] for row in view.shown(rows)], [IDS[1], older["id"]])
        self.assertIn("Folder: site", bots.render(rows, view, 80, 24, now=2000, color=False)[0])
        self.assertIn("All 2", bots.render(rows, view, 80, 24, now=2000, color=False)[1])
        view.cycle_folder(rows, 1)
        self.assertEqual([row["id"] for row in view.shown(rows)], [IDS[0]])
        view.cycle_folder(rows, 1)
        self.assertIsNone(view.folder)
        view.cycle_folder(rows, -1)
        self.assertEqual(view.folder, str(self.root / "JOB"))

    def test_g_groups_bots_by_folder_newest_first(self):
        rows = bots.browsable()
        view = bots.View()
        view.grouped = True
        grouped = bots.render(rows, view, 80, 24, now=2000, color=False)
        # Headings shorten the home folder to ~, which on Windows covers the temp folder.
        self.assertIn(bots.shorten(self.root / "site") + "  1", grouped)
        text = "\n".join(grouped)
        self.assertLess(text.index(bots.shorten(self.root / "site")), text.index(bots.shorten(self.root / "JOB")))
        self.assertIn("Deploy the landing page", text)
        view.grouped = False
        flat = bots.render(rows, view, 80, 24, now=2000, color=False)
        self.assertNotIn(bots.shorten(self.root / "site") + "  1", flat)
        self.assertTrue(any("site · " in line for line in flat))
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(["f", "f", "\r"])):
            self.assertEqual(bots.pick("", rows, out=io.StringIO())["id"], IDS[0])
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(["F", "\r"])):
            self.assertEqual(bots.pick("", rows, out=io.StringIO())["id"], IDS[0])

    def live(self, roster, rows):
        class Gateway:
            temporal_agents = set()

            def agents(self):
                return roster

            def agent(self, ident):
                return None
        live = bots.Live(None, rows, start=False)
        live.load(Gateway(), rows)
        return live

    def test_a_stale_pending_task_is_ready_not_working(self):
        rows = bots.browsable()
        rows = [dict(rows[0], pending={"text": "Deploy"}), dict(rows[1], pending={"text": "Fix"})]
        live = self.live([{"id": IDS[1], "isRunningTurn": False, "name": "CLI · site"},
                          {"id": IDS[0], "isRunningTurn": True, "name": "Resume test fixes"}], rows)
        self.assertEqual([live.state(row) for row in rows], ["ready", "working"])
        view = bots.View(live=live)
        view.tab = 1
        self.assertEqual([bots.title(row) for row in view.shown(rows)], ["JOB"])
        view.tab = 2
        self.assertEqual([bots.title(row) for row in view.shown(rows)], ["site"])
        # A name given in Grok Bot is shown; the default "CLI · folder" one is not.
        self.assertEqual(bots.subject(rows[1], live), "Resume test fixes")
        self.assertEqual(bots.subject(rows[0], live), "Deploy the landing page")

    def test_titles_keep_an_identity_color_from_their_id(self):
        self.assertEqual(bots.identity(IDS[0]), bots.identity(IDS[0]))
        self.assertTrue(all(bots.identity(ident) in bots.PALETTE for ident in IDS))
        self.assertGreater(len({bots.identity(str(n)) for n in range(50)}), 4)
        row = bots.browsable()[0]
        line = bots.item_line(row, False, False, 80, 2000)
        self.assertIn("38;2;" + ";".join(map(str, bots.identity(row["id"]))) + "m" + "Deploy", line)
        renamed = dict(row, reuse_name="Other name", cwd=str(self.home))
        self.assertIn(";".join(map(str, bots.identity(row["id"]))), bots.item_line(renamed, False, False, 80, 2000))

    def test_activity_after_you_last_looked_is_unread_until_opened(self):
        rows = bots.browsable()          # site updated at 1004, JOB at 1003
        live = self.live([{"id": IDS[1], "lastActivityAt": 1100_000, "lastViewedAt": 0},
                          {"id": IDS[0], "lastActivityAt": 1003_000, "lastViewedAt": 0}], rows)
        self.assertEqual([live.state(row) for row in rows], ["ready", "idle"])
        line = bots.item_line(rows[0], False, False, 80, 2000, live=live)
        self.assertIn("38;2;59;130;246m● ", line)
        self.assertIn("○ ", bots.item_line(rows[1], False, False, 80, 2000, live=live))
        # Viewing it in the app counts as seeing it.
        self.assertEqual(self.live([{"id": IDS[1], "lastActivityAt": 1100_000, "lastViewedAt": 1100_000}],
                                   rows).state(rows[0]), "idle")
        # Opening it from the picker marks it seen.
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(["\r"])):
            self.assertEqual(bots.pick("", rows, out=io.StringIO())["id"], IDS[1])
        self.assertIn(IDS[1], bots.seen())
        live.marks = bots.seen()
        self.assertEqual(live.state(rows[0]), "idle")

    def test_without_grok_bot_a_pending_task_is_never_called_working(self):
        rows = [dict(row, pending={"text": "x"}) for row in bots.browsable()]
        self.assertEqual({bots.OFFLINE.state(row) for row in rows}, {"pending"})
        failed = self.live(None, rows)          # an unreadable roster
        self.assertTrue(failed.failed and failed.done)
        self.assertEqual({failed.state(row) for row in rows}, {"pending"})
        view = bots.View()
        view.tab = 1
        self.assertEqual(view.shown(rows), [])

    def test_pick_searches_moves_and_continues(self):
        rows = bots.browsable()
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(["down", "\r"])):
            self.assertEqual(bots.pick("", rows, out=io.StringIO())["id"], IDS[0])
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(["l", "a", "n", "\r"])):
            self.assertEqual(bots.pick("", rows, out=io.StringIO())["id"], IDS[1])
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(["esc"])):
            self.assertIsNone(bots.pick("", rows, out=io.StringIO()))
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(["right"])):
            self.assertIsNone(bots.pick("", rows, out=io.StringIO()))
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(["n"])):
            self.assertEqual(bots.pick("", rows, out=io.StringIO()), bots.NEW)
        # "/" searches, so j and n are typed rather than moving or starting a new bot.
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(["/", "j", "o", "b", "f", "esc", "\r"])):
            self.assertEqual(bots.pick("", rows, out=io.StringIO())["id"], IDS[0])
        # The first Esc clears a search, the second goes back.
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(["x", "esc", "esc", "esc"])):
            self.assertIsNone(bots.pick("", rows, out=io.StringIO()))
        with patch("platform_runtime.Terminal", return_value=FakeTerminal(["\t", "\t", "\t", "\r"])):
            self.assertEqual(bots.pick("", rows, out=io.StringIO())["id"], IDS[1])

    def test_search_keeps_recency_order(self):
        rows = bots.browsable()
        # "e" is a prefix of nothing but appears in both; the newer bot still comes first.
        self.assertEqual([bots.title(row) for row in bots.matches(rows, "e")], ["site", "JOB"])

    def test_left_arrow_in_an_empty_box_opens_the_picker(self):
        from grokbot_ui import CursorInput
        editor = CursorInput(cli.COMMANDS)
        editor.text, editor.pos, editor.cwd = "", 0, str(self.root)
        with patch("star_input.Editor.keys", return_value=iter(["left"])):
            self.assertEqual(list(editor.keys(0, None)), [("wake", "bots")])
        self.assertEqual(editor.text, "")
        self.assertEqual(editor.history, [])
        editor.text, editor.pos = "hello", 5
        with patch("star_input.Editor.keys", return_value=iter(["left"])):
            self.assertEqual(list(editor.keys(0, None)), ["left"])
        editor.text, editor.working = "", 1.0
        with patch("star_input.Editor.keys", return_value=iter(["left"])):
            self.assertEqual(list(editor.keys(0, None)), ["left"])

    def test_piped_bots_lists_every_folder(self):
        with patch.object(bots.Path, "home", return_value=self.home), patch.object(cli, "Gateway"), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["bots", "-C", str(self.home)]), 0)
        text = out.getvalue()
        self.assertIn(IDS[0], text)
        self.assertIn(IDS[1], text)
        self.assertNotRegex(text, re.escape(IDS[2]) + "|" + re.escape(IDS[3]))

    def test_bots_refuses_print_mode(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["bots", "-p", "hi"])

    def test_recap_shows_the_last_exchange(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cli.recap(sessions.load(IDS[0]))
        self.assertIn("Fix the resume tests", out.getvalue())
        self.assertIn("Done: Fix the resume tests", out.getvalue())


if __name__ == "__main__":
    unittest.main()
