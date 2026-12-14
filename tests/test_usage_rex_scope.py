import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import usage_panel


KIRO_WORKFLOW_MONITOR = (
    " WORKFLOW(S)                                                    ● MOUSE ON\n"
    " │ ▶ goal - running │ 0/1 │ 1h 8m 43s │ Tab agent monitor\n"
    " ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    " Steps                   │ Output\n"
    "   └── ◐ [repeat]...     │\n"
    " ❯   └── ◐ ↻1/5 work     │ WORKFLOW OUTPUT [work] j/k scroll · ^d/^u page\n"
    " s steer · p pause · ctrl+x stop · ↑↓ nodes · ←→ workflows · l stack · m\n"
    "  mouse:on · [ ] resize · tab agent monitor · esc back\n"
)


def tab(*blocks):
    return {"layers": [{"blocks": [{"block_id": b} for b in blocks]}]}


class RexScopeTests(unittest.TestCase):
    """In Rex the usage panel counts agents by the pane they run in, so a card
    shows only for providers open on its own tab by default."""

    def setUp(self):
        usage_panel._rex_roots.clear()

    def test_scopes_follow_tab_and_session(self):
        views = {"session:here": {"windows": [tab("block:usage", "block:a", "block:b"), tab("block:c")]},
                 "session:other": {"windows": [tab("block:d")]}}
        roots = {"block:a": 10, "block:b": 20, "block:c": 30, "block:d": 40}
        procs = [(10, 1, ["zsh"]), (11, 10, ["codex"]), (20, 1, ["zsh"]), (21, 20, ["claude"]),
                 (30, 1, ["zsh"]), (31, 30, ["agy"]), (40, 1, ["zsh"]), (41, 40, ["cursor-agent"])]

        def fake(*args):
            if args[0] == "ls":
                return {"sessions": [{"session_id": s} for s in views]}
            if args[:2] == ("session", "inspect"):
                return views[args[2]]
            if args[-1] == "program_status":
                return {"records": [{"state": "working" if args[5] == "block:b" else "idle"}]}
            return {"child": {"pid": roots[args[5]]}}

        names = {"codex": "Codex", "claude": "Claude", "agy": "Antigravity", "cursor-agent": "Cursor"}
        # Rex 1.0 sets no REX_SESSION; one left over from elsewhere must not matter.
        with mock.patch.dict(os.environ, {"REX_SESSION": "session:other"}), \
                mock.patch.object(usage_panel, "rex_json", side_effect=fake), \
                mock.patch.object(usage_panel, "processes", return_value=procs), \
                mock.patch.object(usage_panel, "provider_of", side_effect=lambda p: names.get(p)), \
                mock.patch.object(usage_panel, "star_turns", return_value=[]):
            working = {}
            found = usage_panel.rex_sessions("block:usage", working)
        self.assertEqual(set(found["tab"]), {"Codex", "Claude"})
        self.assertEqual(set(found["workspace"]), {"Codex", "Claude", "Antigravity"})
        self.assertEqual(set(found["all"]), {"Codex", "Claude", "Antigravity", "Cursor"})
        # Claude's pane tells Rex it is working, so its card animates.
        self.assertEqual(working, {"Claude": {"block:b"}})
        self.assertEqual(found["tab"]["Claude"]["working"], 1)
        self.assertEqual(found["tab"]["Codex"]["working"], 0)

    def test_panel_asks_rex_when_only_the_block_is_set(self):
        """Rex 1.0 stopped setting REX_SESSION, which left the panel on the
        no-multiplexer count, where nothing is ever working."""
        stop = mock.Mock()
        stop.is_set.side_effect = [False, True]

        def sessions(me, working):
            working["Codex"] = {"block:a"}
            slot = {"Codex": {"panes": 1, "working": 1}}
            return {scope: slot for scope in usage_panel.SCOPE_ORDER}

        with mock.patch.dict(os.environ, {"REX_BLOCK": "block:usage"}), \
                mock.patch.object(usage_panel, "rex_sessions", side_effect=sessions) as asked, \
                mock.patch.object(usage_panel, "local_sessions", return_value={}) as local, \
                mock.patch.object(usage_panel, "rescope"), \
                mock.patch.object(usage_panel.keep_awake, "tick"), \
                mock.patch.dict(usage_panel.BUSY, clear=True), \
                mock.patch.dict(usage_panel.SESSIONS, {s: {} for s in usage_panel.SCOPE_ORDER}), \
                mock.patch.multiple(usage_panel, HERDR_OK=False, SCOPES=usage_panel.SCOPES):
            for name in ("HERDR_PANE_ID", "REX_SESSION", "TMUX"):
                os.environ.pop(name, None)
            usage_panel.watch_sessions(stop)
            self.assertEqual(usage_panel.BUSY, {"Codex": 1})
        asked.assert_called_once_with("block:usage", mock.ANY)
        local.assert_not_called()


class RexScreenWorkingTests(unittest.TestCase):
    """Cursor and Kiro don't report their state to Rex, so their screens are
    read the way Herdr's detection rules read them."""

    def test_cursor_working_lines(self):
        read = usage_panel.cursor_screen_working
        self.assertTrue(read("plan\n  ⠋ Generating\n  ctrl+c to stop\n"))
        self.assertTrue(read("  ⠙ Reading files\n"))
        self.assertTrue(read("2 background tasks\n"))
        self.assertFalse(read("  → Add a follow-up\n  Claude Opus 5.5 300K Medium\n"))

    def test_an_approval_prompt_is_not_working(self):
        self.assertFalse(usage_panel.cursor_screen_working("⠋ Running\nRun this command?\nSkip (esc or n)\n"))

    def test_kiro_working_by_footer_or_title(self):
        self.assertTrue(usage_panel.kiro_screen_working("Kiro is working · type to steer\n"))
        self.assertTrue(usage_panel.kiro_screen_working("", "◐ kiro: thinking"))
        self.assertFalse(usage_panel.kiro_screen_working("> \n", "kiro"))

    def test_kiro_workflow_monitor_takes_over_from_chat_status(self):
        status = {"records": [{"state": "done", "app": "kiro-cli"}]}
        with mock.patch.object(usage_panel, "rex_json", side_effect=lambda *args: status
                               if args[-1] == "program_status" else {"title": ""}), \
                mock.patch.object(usage_panel, "rex_text", return_value=KIRO_WORKFLOW_MONITOR):
            self.assertTrue(usage_panel.rex_working("s", "b", {"Kiro": 1}))

        for state in ("paused", "completed", "failed", "aborted"):
            with self.subTest(state=state):
                self.assertFalse(usage_panel.kiro_screen_working(KIRO_WORKFLOW_MONITOR.replace(
                    "goal - running", f"goal - {state}")))
        self.assertFalse(usage_panel.kiro_screen_working("WORKFLOW(S)\nNo active workflows. Esc to return."))
        self.assertFalse(usage_panel.kiro_screen_working("│ ▶ goal - running │ 0/1"))

    def test_kiro_monitor_counts_running_workflow_on_another_tab(self):
        screen = KIRO_WORKFLOW_MONITOR.replace(" │ ▶ goal - running",
                                               " 1:⏸ goal 0/1  2:▶ other 0/2\n │ ⏸ goal - paused")
        self.assertTrue(usage_panel.kiro_screen_working(screen))
        self.assertFalse(usage_panel.kiro_screen_working(screen.replace("2:▶", "2:✓")))

    def test_kiro_workflows_in_chat_activity_tray(self):
        for summary in ("● 1 workflow running · steps 0/1 · ctrl+x expand",
                        "* 2 workflows running, 1 paused . steps 1/3",
                        "● 1 running · ctrl+x"):
            with self.subTest(summary=summary):
                self.assertTrue(usage_panel.kiro_screen_working(summary + "\n› Ask a question\n"))
        expanded = ("  activity · ctrl+x collapse\n  workflows (1)\n"
                    "  └── ▶ goal · running · steps 0/1\n  ctrl+g monitor · /workflow list")
        self.assertTrue(usage_panel.kiro_screen_working(expanded))
        self.assertFalse(usage_panel.kiro_screen_working(expanded.replace("running", "paused")))
        self.assertFalse(usage_panel.kiro_screen_working("● 1 workflow paused · steps 0/1"))
        self.assertFalse(usage_panel.kiro_screen_working("● 1 workflow · steps 0/1"))
        self.assertFalse(usage_panel.kiro_screen_working(KIRO_WORKFLOW_MONITOR + "\nRun this command?\n"))

    def test_screen_is_read_only_without_a_working_status(self):
        calls = []

        def text(*args):
            calls.append(args)
            return "  ⠋ Generating\n"

        status = {"records": [{"state": "done", "app": "claude-code"}]}   # left by an earlier program
        with mock.patch.object(usage_panel, "rex_json", side_effect=lambda *a: status if a[-1] == "program_status"
                               else {"title": ""}), \
                mock.patch.object(usage_panel, "rex_text", side_effect=text):
            self.assertTrue(usage_panel.rex_working("s", "b", {"Cursor": 1}))
            self.assertFalse(usage_panel.rex_working("s", "b", {"Codex": 1}))
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
