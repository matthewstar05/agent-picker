"""Moving a Rex tab's agents: which panes, when it is safe, and what is typed."""
import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import herdr_ai
import rex_ai
import rex_route

ME, ENV = "block:fs", {"REX_BLOCK": "block:fs"}   # all Rex 1.0 sets
PICKER = [sys.executable, str(herdr_ai.ENTRY)]
# Reading order is agy, codex, claude, picker, cursor; listed out of order on purpose.
RECTS = {"block:cursor": [0.33, 0.41, 0.33, 0.41], "block:fs": [0, 0.82, 0.66, 0.18],
         "block:agy": [0, 0, 0.33, 0.41], "block:usage": [0.66, 0.55, 0.33, 0.45],
         "block:claude": [0.66, 0, 0.33, 0.55], "block:codex": [0.33, 0, 0.33, 0.41],
         "block:picker": [0, 0.41, 0.33, 0.41]}


class FakeRex:
    """A tab of blocks; groups holds what runs in each one that is not at its shell."""

    def __init__(self):
        self.groups, self.status, self.typed, self.screens, self.background = {}, {}, {}, {}, {}
        self.cwd = "/old"
        self.labels = {"block:usage": "usage"}
        self.blocks = list(RECTS)
        self.run("block:agy", 100, "agy", "Antigravity")
        self.run("block:codex", 200, "codex", "Codex")
        self.run("block:claude", 300, "claude", "Claude")
        self.run("block:cursor", 500, "cursor-agent", "Cursor")
        self.groups["block:picker"] = [(400, 0, [*PICKER, "--picker-return"])]
        self.groups["block:usage"] = [(600, 0, [*PICKER, "--picker-usage"])]
        for name in ("agy", "codex", "claude", "cursor"):
            self.status["block:" + name] = "idle"

    def run(self, block, pgid, program, provider):
        self.groups[block] = [(pgid, 0, [*PICKER, "--picker-return", "--picker-launch", provider]),
                              (pgid + 1, pgid, ["/bin/" + program, "--model", "m"]),
                              (pgid + 2, pgid + 1, ["node", "mcp.js"])]

    def processes(self, pgid):
        for rows in self.groups.values():
            if rows and rows[0][0] == pgid:
                return [{"pid": pid, "name": "", "argv": argv} for pid, _, argv in rows[:2]]
        return []

    def stop(self, herdr, panes):
        for pane in panes:
            self.groups.pop(pane, None)

    def text(self, *args):
        screens = self.screens.get(args[4])
        return screens.pop(0) if screens else "still"

    def __call__(self, *args, json_out=True, parse=False):
        if args[:2] == ("session", "inspect"):
            layout = None
            for block in self.blocks:
                leaf = {"block_id": block, "rect": RECTS[block]}
                layout = leaf if layout is None else {"rect": [0, 0, 1, 1], "split": {"before": layout, "after": leaf}}
            blocks = [{"block_id": b, "label": self.labels.get(b, "shell"), "flavor": rex_ai.SHELL}
                      for b in self.blocks]
            return {"windows": [{"layers": [{"kind": "tiled", "layout": layout, "blocks": blocks}]}]}
        if args[0] == "send":
            self.typed.setdefault(args[4], []).append(args[5])
            return {}
        if args[0] == "whoami":
            return {"session_id": "session:s", "window_id": "window:w", "block_id": ME}
        block, method = args[5], args[6]
        if method == "program_status":
            state = self.status.get(block)
            return {"records": ([{"state": state}] if state else []) + self.background.get(block, [])}
        if method == "process":
            login = {"pid": 1, "name": "login"}
            rows = self.groups.get(block)
            if not rows:
                return {"foreground": {"pid": 9000, "name": "zsh", "cwd": self.cwd}, "ancestors": [login]}
            return {"foreground": {"pid": rows[0][0], "name": "Python", "cwd": self.cwd},
                    "ancestors": [{"pid": 9000, "name": "zsh"}, login]}
        return {"title": ""}


class RexRouteTests(unittest.TestCase):
    def setUp(self):
        self.rex = FakeRex()
        self.sessions = {}
        self.target = tempfile.TemporaryDirectory()
        self.addCleanup(self.target.cleanup)
        self.cwd = str(Path(self.target.name).resolve())
        self.stopped = []

        def stop(herdr, panes):
            self.stopped += panes
            self.rex.stop(herdr, panes)

        for patcher in (patch.dict(os.environ, ENV),
                        patch.object(rex_route.sys, "platform", "darwin"),
                        patch.object(rex_route.os, "getpgid", lambda pid: pid, create=True),
                        patch.object(rex_route, "foreground_processes", self.rex.processes),
                        patch.object(rex_route, "conversation", lambda name, pid: self.sessions.get(name)),
                        patch.object(rex_route.time, "sleep", lambda s: None),
                        patch.object(herdr_ai, "stop_panes", stop)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rex_ai.main(list(argv), self.rex, self.cwd)
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def line(self, block):
        """What was typed at the block's prompt after it moved to the target."""
        clear, cd, command = self.rex.typed[block]
        self.assertEqual(clear, "\x03\x15")
        self.assertIn(herdr_ai.cd_command(self.cwd), cd)
        self.assertTrue(cd.endswith("\n") and command.endswith("\n"))
        return shlex.split(command.strip("\x15\n"))

    def test_panels_are_in_reading_order_without_fs_and_usage(self):
        self.assertEqual(rex_route.tab_panels(self.rex, "session:s", ME),
                         ["block:agy", "block:codex", "block:claude", "block:picker", "block:cursor"])

    def test_refresh_restarts_every_idle_agent_and_leaves_usage_and_fs(self):
        self.assertEqual(self.main("--refresh"), 0)
        self.assertEqual(set(self.rex.typed), {"block:agy", "block:codex", "block:claude",
                                               "block:picker", "block:cursor"})
        self.assertEqual(self.line("block:claude"), [*PICKER, "--picker-return", "--picker-launch", "Claude"])
        self.assertEqual(self.line("block:picker"), [*PICKER, "--picker-return"])
        self.assertIn("rexai: refreshed panel 1, panel 2, panel 3, panel 4, panel 5 in " + self.cwd, self.out)
        self.assertNotIn("herdr-ai", self.out)

    def test_working_and_blocked_agents_keep_running(self):
        self.rex.status.update({"block:codex": "working", "block:claude": "blocked"})
        self.assertEqual(self.main("--refresh"), 0)
        self.assertFalse({"block:codex", "block:claude"} & set(self.stopped + list(self.rex.typed)))
        self.assertEqual(self.out.count("kept "), 2)

    def test_a_known_conversation_is_resumed_and_other_providers_start_fresh(self):
        self.sessions["Codex"] = "thread-1"
        self.main("--refresh")
        args = self.line("block:codex")
        self.assertEqual(args[2:4], ["--picker-return", "--picker-relaunch"])
        import session_refresh
        self.assertEqual(session_refresh.decode(args[4]), ["/bin/codex", "--model", "m", "resume", "thread-1"])
        self.assertIn("started panel 1", self.out)

    def test_an_unknown_program_is_never_stopped(self):
        self.rex.groups["block:picker"] = [(400, 0, ["python3", "christmas.py"])]
        self.assertEqual(self.main("--assign-panel", "4"), 1)
        self.assertIn("panel 4 was not moved", self.err)
        self.main("--refresh")
        self.assertNotIn("block:picker", self.stopped)
        self.assertNotIn("block:picker", self.rex.typed)

    def test_an_assigned_agent_with_a_running_background_task_still_moves(self):
        # Claude Code reports a background shell, such as a dev server, as its own working record.
        self.rex.run("block:picker", 400, "claude", "Claude")
        self.rex.status["block:picker"] = "idle"
        self.rex.background["block:picker"] = [{"id": "bqq48lbqh", "state": "working"}]
        self.main("--refresh")
        self.assertNotIn("block:picker", self.stopped)
        self.assertEqual(self.main("--assign-panel", "4"), 0)
        self.assertEqual(self.stopped[-1:], ["block:picker"])
        self.assertIn("panel 4 restarted", self.out)

    def test_an_assigned_agent_that_is_itself_working_or_blocked_is_kept(self):
        self.rex.background["block:claude"] = [{"id": "task", "state": "working"}]
        for state in ("working", "blocked"):
            self.rex.status["block:claude"] = state
            self.assertEqual(self.main("--assign-panel", "3"), 1)
        self.rex.status["block:claude"] = "idle"
        self.rex.background["block:claude"] = [{"id": "task", "state": "blocked"}]
        self.assertEqual(self.main("--assign-panel", "3"), 1)
        self.assertEqual(self.stopped, [])

    def test_an_idle_shell_panel_gets_the_selector(self):
        self.rex.stop(None, ["block:agy"])
        self.main("--assign-panel", "1")
        self.assertEqual(self.line("block:agy"), [*PICKER, "--picker-return"])

    def test_assign_moves_only_the_numbered_panel(self):
        for number, block in enumerate(("agy", "codex", "claude", "picker", "cursor"), 1):
            self.rex = FakeRex()
            with patch.object(rex_route, "foreground_processes", self.rex.processes):
                self.stopped.clear()
                self.assertEqual(self.main("--assign-panel", str(number)), 0)
                self.assertEqual(self.stopped, ["block:" + block])
                self.assertEqual(set(self.rex.typed), {"block:" + block})

    def test_an_agent_without_status_moves_only_while_its_screen_is_still(self):
        self.rex.run("block:agy", 100, "kiro-cli", "Kiro")
        del self.rex.status["block:agy"]
        self.rex.screens["block:agy"] = ["spinner 1", "spinner 2"]
        self.assertEqual(self.main("--assign-panel", "1"), 1)
        self.assertEqual(self.stopped, [])
        self.assertEqual(self.main("--assign-panel", "1"), 0)

    def test_a_pane_that_changes_during_planning_is_kept(self):
        count = []
        plain = self.rex.processes

        def changing(pgid):
            if pgid == 100:
                count.append(1)
                if len(count) > 2:   # a prompt was submitted between planning and stopping
                    self.rex.status["block:agy"] = "working"
            return plain(pgid)

        with patch.object(rex_route, "foreground_processes", changing):
            self.assertEqual(self.main("--assign-panel", "1"), 1)
        self.assertEqual(self.stopped, [])

    def test_a_tab_without_agents_returns_3_and_changes_nothing(self):
        self.rex.groups.clear()
        self.assertEqual(self.main("--refresh"), 3)
        self.assertEqual((self.rex.typed, self.stopped), ({}, []))

    def test_a_tab_that_is_not_a_workbench_leaves_shells_alone_and_cannot_assign(self):
        self.rex.blocks.remove("block:cursor")
        self.rex.stop(None, ["block:agy"])
        self.assertEqual(self.main("--assign-panel", "1"), 3)
        self.assertEqual(self.main("--refresh"), 0)
        self.assertNotIn("block:agy", self.rex.typed)

    def test_an_unreported_process_and_a_pane_without_a_shell_count_as_busy(self):
        panes = rex_route.Panes(self.rex, "session:s", [])
        with patch.object(panes, "call", return_value={"foreground": None}), \
                patch.object(rex_route.os, "getpgrp", lambda: 77, create=True):
            self.assertEqual(herdr_ai.busy(panes.process_info("b")), 77)
        with patch.object(panes, "call", return_value={"foreground": {"pid": 400, "name": "vim"},
                                                       "ancestors": [{"name": "login"}]}):
            self.assertEqual(herdr_ai.busy(panes.process_info("b")), 400)

    def test_stop_failure_is_reported_under_rexai(self):
        with patch.object(herdr_ai, "stop_panes", side_effect=SystemExit("herdr-ai: panes did not stop")):
            with self.assertRaisesRegex(RuntimeError, "^panes did not stop"):
                self.main("--refresh")

    def test_windows_and_outside_rex_change_nothing(self):
        with patch.object(rex_route.sys, "platform", "win32"):
            self.assertEqual(self.main("--refresh"), 2)
        with patch.dict(os.environ, {"REX_BLOCK": ""}):
            self.assertEqual(self.main("--assign-panel", "1"), 2)
        self.assertEqual(self.stopped, [])


class ConversationTests(unittest.TestCase):
    MAIN, SUB = "01a23329-3ef8-7810-bb28-a35759aa845d", "01a23344-a3eb-7362-8589-525e3f2808db"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def rollout(self, ident, source):
        path = self.root / f"rollout-2026-12-01T11-51-10-{ident}.jsonl"
        path.write_text(json.dumps({"payload": {"id": ident, "source": source}}) + "\n", encoding="utf-8")
        return path.as_posix()

    def codex(self, files):
        with patch.object(rex_route, "open_files", return_value=files):
            return rex_route.conversation("Codex", 1)

    def test_codex_ignores_its_subagents_threads(self):
        main, sub = self.rollout(self.MAIN, "cli"), self.rollout(self.SUB, {"subagent": {}})
        self.assertEqual(self.codex([sub, main, main]), self.MAIN)
        self.assertIsNone(self.codex([sub]))
        self.assertIsNone(self.codex([]))

    def test_two_user_threads_are_ambiguous(self):
        self.assertIsNone(self.codex([self.rollout(self.MAIN, "cli"), self.rollout(self.SUB, "cli")]))

    def test_claude_session_must_name_this_process(self):
        (self.root / "sessions").mkdir()
        path = self.root / "sessions" / "7.json"
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.root)}):
            self.assertIsNone(rex_route.conversation("Claude", 7))
            path.write_text(json.dumps({"pid": 7, "sessionId": "abc"}), encoding="utf-8")
            self.assertEqual(rex_route.conversation("Claude", 7), "abc")
            path.write_text(json.dumps({"pid": 8, "sessionId": "abc"}), encoding="utf-8")
            self.assertIsNone(rex_route.conversation("Claude", 7))


@unittest.skipIf(sys.platform == "win32", "process groups and ps")
class ProcessTests(unittest.TestCase):
    def test_reads_exact_arguments_of_a_live_group(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; print('up', flush=True); time.sleep(30)",
                                  "two words", ""], stdout=subprocess.PIPE, start_new_session=True)
        try:
            child.stdout.readline()
            deadline = time.monotonic() + 5
            while not rex_route.group_members(child.pid) and time.monotonic() < deadline:
                time.sleep(0.05)
            found = rex_route.foreground_processes(child.pid)
        finally:
            child.kill()
            child.wait()
            child.stdout.close()
        self.assertEqual(found[0]["pid"], child.pid)
        self.assertEqual(found[0]["argv"][-2:], ["two words", ""])


if __name__ == "__main__":
    unittest.main()
