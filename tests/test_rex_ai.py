import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import rex_ai


class FakeRex:
    """Records rex calls; answers the layout calls the way the server does."""

    def __init__(self, windows=None):
        self.calls, self.splits, self.typed, self.resizes = [], [], {}, []
        self.windows = windows or []
        self.count = 0

    def new_block(self):
        self.count += 1
        return f"block:{self.count}"

    rows = 70

    def __call__(self, *args, json_out=True, parse=False):
        self.calls.append(args)
        if args[:2] == ("block", "call") and args[-1] == "size":
            return {"rows": self.rows, "columns": 236, "desired": [{}]} if self.rows else {}
        if args[0] == "whoami":
            return {"session_id": "session:s", "window_id": "window:me", "block_id": "block:me"}
        if args[:2] == ("session", "inspect"):
            return {"windows": self.windows}
        if args[:2] == ("window", "new"):
            return {"window_id": "window:new", "block_ids": ["block:root"]}
        if args[0] == "new":
            return {"session_id": "session:new",
                    "initial_windows": [{"window_id": "window:first", "block_ids": ["block:root"]}]}
        if args[0] == "send":
            self.typed.setdefault(args[4], []).append(args[5].lstrip("\x15"))
        return {}

    def api(self, session, method, payload):
        if method == "session.resize_pane":
            self.resizes.append(payload)
            return {}
        self.splits.append(payload)
        count = 2 if payload["layout"]["split"]["direction"] == "vertical" else 4
        return {"block_ids": [self.new_block() for _ in range(count)]}


def windows(blocks):
    return [{"window_id": "window:me", "layers": [{"blocks": [{"block_id": b} for b in blocks]}]}]


class RexAiTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.state = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict(os.environ, {"AGENT_PICKER_STATE_HOME": self.state.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.state.cleanup)

    def run_main(self, rex, argv=(), env=None, tty=False, *, in_place_only=False):
        env = {"REXAI_DRY": "0", **(env or {})}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(rex_ai, "browser_wanted", return_value=False), \
                mock.patch.object(rex_ai, "spawn_fit") as self.spawned, \
                mock.patch.object(sys.stdin, "isatty", return_value=tty), \
                mock.patch.object(sys.stdout, "isatty", return_value=tty), \
                mock.patch("builtins.print"):
            for name in ("REX_SESSION", "REX_BLOCK"):
                if name not in (env or {}):
                    os.environ.pop(name, None)
            return rex_ai.main(list(argv), rex, "/work/proj", in_place_only=in_place_only)

    def test_builds_standard_with_equal_agent_columns(self):
        rex = FakeRex()
        self.assertEqual(self.run_main(rex), 0)
        side, grid = rex.splits
        self.assertEqual((side["anchor_id"], side["direction"], side["side"], side["ratio"]),
                         ("block:root", "horizontal", "after", 0.6667))
        self.assertEqual(side["layout"]["split"]["ratio"], 0.5541)
        self.assertEqual((grid["direction"], grid["side"]), ("vertical", "before"))
        self.assertEqual(grid["ratio"], round(1 - (rex_ai.FS_ROWS + rex_ai.CHROME) / 74, 4))
        self.assertEqual(grid["layout"]["split"]["ratio"], 0.5)
        self.assertEqual(grid["layout"]["split"]["before"]["split"]["ratio"], 0.5)
        self.assertTrue(all(n["block"]["options"]["cwd"] == "/work/proj"
                            for n in side["layout"]["split"].values() if isinstance(n, dict)))

    def test_only_fs_and_usage_have_fixed_labels(self):
        for argv in ([], ["--selectors"]):
            with self.subTest(argv=argv):
                rex = FakeRex()
                self.run_main(rex, argv)
                side, grid = (split["layout"]["split"] for split in rex.splits)
                self.assertEqual(side["after"]["block"]["label"], "usage")
                self.assertNotIn("label", side["before"]["block"])
                for column in ("before", "after"):
                    for row in ("before", "after"):
                        self.assertNotIn("label", grid[column]["split"][row]["block"])
                renames = [call for call in rex.calls if call[:2] == ("block", "rename")]
                self.assertEqual(renames, [("block", "rename", "-s", "session:new", "block:root", "fs")])

    def test_fs_keeps_its_rows_in_any_tab_height(self):
        for rows, want in ((44, 0.7292), (100, 0.875)):
            rex = FakeRex()
            rex.rows = rows
            self.run_main(rex)
            self.assertEqual(rex.splits[1]["ratio"], want)

    def test_saved_layout_is_used_for_rexai_and_single_pane_agent(self):
        sizes = {**rex_ai.SIZES, "side": 0.64, "terminal": 0.8243, "rows": 0.48}
        saved = {"sizes": sizes, "zoom": {"picker": -4, "terminal": 0},
                 "christmas": "christmas", "cursor_provider": "Cursor", "focus": "agy"}
        path = Path(self.state.name) / "rexai-layout.json"
        path.write_text(json.dumps(saved), encoding="utf-8")
        env = {"REX_SESSION": "session:s", "REX_BLOCK": "block:me"}
        for argv, in_place_only in (([], False), ([], True), (["--selectors"], False)):
            with self.subTest(argv=argv, in_place_only=in_place_only):
                rex = FakeRex(windows(["block:me"]))
                with mock.patch.object(rex_ai.shutil, "which", return_value="/local tools/christmas"):
                    self.assertEqual(self.run_main(rex, argv, env=env, tty=True, in_place_only=in_place_only), 0)
                self.assertEqual(rex.splits[0]["ratio"], 0.64)
                self.assertEqual(rex.splits[1]["ratio"], 0.8243)
                grid = rex.splits[1]["layout"]["split"]
                self.assertEqual(grid["before"]["split"]["ratio"], 0.48)
                self.assertIn(("focus", "-s", "session:s", "block:3"), rex.calls)
                self.assertEqual(self.spawned.call_args.kwargs["christmas"], not argv)
                if argv:
                    self.assertTrue(rex.typed["block:4"][0].endswith("--picker-return"))
                    self.assertTrue(rex.typed["block:6"][0].endswith("--picker-return"))
                else:
                    self.assertEqual(rex.typed["block:4"], ["'/local tools/christmas'"])
                    self.assertTrue(rex.typed["block:6"][0].endswith("--picker-launch Cursor"))
        rex = FakeRex()
        with mock.patch.object(rex_ai.shutil, "which", return_value=None):
            self.run_main(rex)
        self.assertTrue(rex.typed["block:4"][0].endswith("--picker-return"))
        self.assertFalse(self.spawned.call_args.kwargs["christmas"])

    def test_saved_providers_override_workbench_slots(self):
        saved = {"sizes": rex_ai.SIZES, "zoom": {"picker": -2},
                 "providers": {"picker": "Codex", "cursor": "Grok Bot", "usage": "Codex"},
                 "christmas": "christmas", "cursor_provider": "Cursor"}
        path = Path(self.state.name) / "rexai-layout.json"
        path.write_text(json.dumps(saved), encoding="utf-8")
        env = {"REX_SESSION": "session:s", "REX_BLOCK": "block:me"}
        for argv in ([], ["--selectors"]):
            with self.subTest(argv=argv):
                rex = FakeRex(windows(["block:me"]))
                with mock.patch.object(rex_ai.shutil, "which", return_value="/local/christmas"):
                    self.run_main(rex, argv, env=env, tty=True, in_place_only=True)
                self.assertFalse(self.spawned.call_args.kwargs["christmas"])
                self.assertTrue(rex.typed["block:2"][0].endswith("--picker-usage"))
                if argv:
                    self.assertTrue(rex.typed["block:4"][0].endswith("--picker-return"))
                    self.assertTrue(rex.typed["block:6"][0].endswith("--picker-return"))
                else:
                    self.assertTrue(rex.typed["block:4"][0].endswith("--picker-launch Codex"))
                    self.assertTrue(rex.typed["block:6"][0].endswith("--picker-launch 'Grok Bot'"))

    def test_fit_overrides_saved_picker_zoom_only_for_christmas(self):
        saved = {"zoom": {"agy": -2, "picker": -1}}
        args = ["rex", "session:s", '{"picker": "block:picker"}', "0.85"]
        with mock.patch.object(rex_ai, "load_layout", return_value=saved), \
                mock.patch.object(rex_ai, "fit_terminal"), \
                mock.patch.object(rex_ai, "apply_zoom") as apply_zoom:
            rex_ai.fit_main(args + ["--christmas"])
            self.assertEqual(list(apply_zoom.call_args.kwargs["zoom"].items()),
                             [("picker", None), ("agy", -2)])
            rex_ai.fit_main(args)
            self.assertEqual(apply_zoom.call_args.kwargs["zoom"], {"agy": -2, "picker": -1})

    def test_saved_layout_refits_to_its_ratios_instead_of_default_fs_rows(self):
        rex = FakeRex()
        sizes = {**rex_ai.SIZES, "terminal": 0.8243}
        panes = {r: "block:" + r for r in (*rex_ai.PANES, "terminal")}
        with mock.patch.object(rex_ai, "remember_chrome") as remember:
            self.assertEqual(rex_ai.fit_terminal(rex, "session:s", panes, sizes["terminal"],
                                                sleep=lambda _: None, saved_sizes=sizes), 0.8243)
        self.assertEqual([r["ratio"] for r in rex.resizes], [0.6667, 0.5541, 0.5, 0.5, 0.5, 0.8243])
        remember.assert_not_called()

    def test_drawn_tab_gets_every_border_back_and_fs_its_rows(self):
        heights = iter([6, 6, 8, 9, 9, 9])

        class Drawn(FakeRex):
            def __call__(self, *args, json_out=True, parse=False):
                if args[:2] == ("block", "call") and args[5] == panes["terminal"]:
                    self.calls.append(args)
                    return {"rows": next(heights), "desired": [{}]}
                return super().__call__(*args, json_out=json_out, parse=parse)

        rex = Drawn()
        panes = {r: "block:" + r for r in ("agy", "picker", "codex", "cursor", "claude", "usage", "terminal")}
        ratio = rex_ai.fit_terminal(rex, "session:s", panes, 0.84, sleep=lambda _: None)
        self.assertLess(ratio, 0.84)
        # Autobalance evened the tab out: the side column and usage come back.
        side = [r for r in rex.resizes if r["after_block_id"] == "block:claude"]
        usage = [r for r in rex.resizes if r["after_block_id"] == "block:usage"]
        self.assertEqual({r["ratio"] for r in side}, {rex_ai.SIZES["side"]})
        self.assertEqual({r["ratio"] for r in usage}, {rex_ai.SIZES["usage"]})
        self.assertEqual(len(side), 2)   # once, then again for a late rebalance
        fs = [r for r in rex.resizes if r["after_block_id"] == "block:terminal"]
        self.assertEqual(fs[-1]["ratio"], ratio)

    def test_undrawn_tab_is_left_alone(self):
        rex = FakeRex()
        rex.rows = 0
        rex_ai.fit_terminal(rex, "session:s", {"agy": "a", "picker": "p", "terminal": "t"}, 0.85,
                            wait=0, sleep=lambda _: None)
        self.assertEqual(rex.resizes, [])

    def test_measured_chrome_is_remembered_for_the_next_layout(self):
        sizes = {"block:agy": 26, "block:picker": 26, "block:terminal": 11, "block:claude": 49, "block:usage": 17}

        class Drawn(FakeRex):
            def __call__(self, *args, json_out=True, parse=False):
                if args[:2] == ("block", "call") and args[-1] == "size":
                    return {"rows": sizes[args[5]], "desired": [{}]}
                return super().__call__(*args, json_out=json_out, parse=parse)

        panes = {r: "block:" + r for r in ("agy", "picker", "codex", "cursor", "claude", "usage", "terminal")}
        rex_ai.fit_terminal(Drawn(), "session:s", panes, 0.8, sleep=lambda _: None)
        self.assertEqual(rex_ai.chrome(), 3)

    def test_unknown_height_falls_back_to_a_fixed_share(self):
        rex = FakeRex()
        rex.rows = 0
        self.run_main(rex)
        self.assertEqual(rex.splits[1]["ratio"], rex_ai.SIZES["terminal"])

    def test_panes_run_the_picker_without_herdr_handoff(self):
        rex = FakeRex()
        self.run_main(rex)
        lines = [line for typed in rex.typed.values() for line in typed]
        self.assertEqual(len(lines), 6)
        self.assertTrue(any("--picker-launch Claude" in line for line in lines))
        self.assertTrue(any(line.endswith("--picker-usage") for line in lines))
        self.assertFalse(any("--picker-solo" in line for line in lines))

    def test_selectors_put_a_selector_in_every_agent_pane(self):
        rex = FakeRex()
        self.run_main(rex, ["--selectors"])
        lines = [line for typed in rex.typed.values() for line in typed]
        self.assertEqual(sum(line.endswith("--picker-return") for line in lines), 5)

    def test_outside_rex_opens_a_session(self):
        rex = FakeRex()
        self.run_main(rex, ["demo"])
        self.assertIn(("new", "demo", "-c", "/work/proj", "--window", "demo"), rex.calls)
        self.assertTrue(any(c[0] == "do" and c[1] == "session.select" for c in rex.calls))

    def test_busy_tab_gets_a_new_tab_built_out_of_sight(self):
        rex = FakeRex(windows(["block:me", "block:other"]))
        self.run_main(rex, env={"REX_SESSION": "session:s", "REX_BLOCK": "block:me"}, tty=True)
        self.assertIn(("window", "new", "-s", "session:s", "proj", "-c", "/work/proj", "--focus=false"), rex.calls)
        self.assertEqual(rex.splits[0]["anchor_id"], "block:root")
        # Shown only once it is finished, so Autobalance never sees panes open.
        self.assertEqual(rex.calls[-2:], [("focus", "-s", "session:s", "window:new"),
                                          ("do", "session.select", "session_id=session:s", "window_id=window:new")])
        self.assertFalse(any(c[0] == "swap" for c in rex.calls))

    def test_single_pane_tab_moves_its_pane_into_the_finished_layout(self):
        rex = FakeRex(windows(["block:me"]))
        self.assertEqual(self.run_main(rex, env={"REX_SESSION": "session:s", "REX_BLOCK": "block:me"},
                                       tty=True, in_place_only=True), 0)
        order = [c[:2] for c in rex.calls]
        self.assertIn(("swap", "-s"), order)
        self.assertIn(("swap", "-s", "session:s", "block:me", "block:root"), rex.calls)
        self.assertIn(("window", "close", "-s", "session:s", "window:me"), rex.calls)
        self.assertLess(order.index(("swap", "-s")), order.index(("focus", "-s")))
        self.assertLess(order.index(("focus", "-s")), order.index(("window", "close")))
        self.assertEqual(self.spawned.call_args[0][2]["terminal"], "block:me")

    def test_rex_block_alone_is_enough_to_lay_out_in_place(self):
        """Rex 1.0 stopped setting REX_SESSION, which left bare agent on its selector."""
        for env in ({"REX_BLOCK": "block:me"}, {"REX_BLOCK": "block:me", "REX_SESSION": "session:old"}):
            with self.subTest(env=env):
                rex = FakeRex(windows(["block:me"]))
                self.assertEqual(self.run_main(rex, env=env, tty=True, in_place_only=True), 0)
                self.assertIn(("swap", "-s", "session:s", "block:me", "block:root"), rex.calls)
                self.assertIn(("do", "session.select", "session_id=session:s", "window_id=window:new"), rex.calls)
                self.assertFalse(any(c[0] == "new" for c in rex.calls))
        rex = FakeRex(windows(["block:me", "block:other"]))
        self.assertIsNone(self.run_main(rex, env={"REX_BLOCK": "block:me"}, tty=True, in_place_only=True))
        self.assertFalse(rex.splits)

    def test_in_place_only_leaves_a_split_tab_alone(self):
        rex = FakeRex(windows(["block:me", "block:other"]))
        self.assertIsNone(self.run_main(rex, env={"REX_SESSION": "session:s", "REX_BLOCK": "block:me"},
                                        tty=True, in_place_only=True))
        self.assertEqual(rex.calls, [("whoami",), ("session", "inspect", "session:s")])
        self.assertFalse(rex.splits)

    def test_fs_row_is_fitted_after_the_layout(self):
        rex = FakeRex()
        self.run_main(rex)
        self.spawned.assert_called_once()

    def zoom(self, start="block:terminal", refuse=False, wander=None, stray=None, ok=False,
             zoom=rex_ai.ZOOM, initial=None, minimum=-4):
        panes = {r: "block:" + r for r in ("agy", "picker", "codex", "cursor", "claude", "usage", "terminal")}

        class App(FakeRex):
            focus = start

            def __call__(self, *args, **kwargs):
                self.calls.append(args)
                if args[:2] == ("session", "inspect"):
                    return {"active_window_id": "w", "windows": [{"window_id": "w", "focused_block_id": self.focus}]}
                if args[:2] == ("block", "call"):
                    return {"rows": 20, "desired": [{}], "cell_height_px": 28 + self.zoomed.get(args[5], 0)}
                if args[0] == "focus":
                    self.focus = wander or args[-1]
                if args[0] == "do" and refuse:
                    raise RuntimeError("Turn on Remote Control")
                if args[0] == "do" and "client.font" in args[-1]:
                    # The app zooms its focused pane, whatever -b says.
                    block = stray or self.focus
                    if args[-1].endswith("reset"):
                        self.zoomed[block] = 0
                    elif args[-1].endswith("increase"):
                        self.zoomed[block] = self.zoomed.get(block, 0) + 1
                    else:
                        level = self.zoomed.get(block, 0)
                        if level <= minimum:
                            raise RuntimeError('Error: "Decrease Font Size" isn\'t available here right now.')
                        self.zoomed[block] = level - 1
                return {}

        rex = App()
        rex.zoomed = initial or {}
        rex.delays = []
        self.assertEqual(rex_ai.apply_zoom(rex, "session:s", panes, sleep=rex.delays.append, zoom=zoom), ok)
        return rex

    def test_zoom_sets_each_panes_steps_and_restores_focus(self):
        rex = self.zoom(ok=True)
        self.assertEqual(rex.zoomed, {"block:" + r: n for r, n in rex_ai.ZOOM.items()})
        self.assertEqual(rex.focus, "block:terminal")
        self.assertEqual(rex.delays, [0.12] * len(rex_ai.ZOOM))  # no delay per acknowledged font step

    def test_saved_zoom_resets_an_inherited_fs_font_only_when_needed(self):
        zoom = {"picker": -4, "terminal": 0}
        rex = self.zoom(ok=True, zoom=zoom, initial={"block:terminal": -1})
        self.assertEqual(rex.zoomed, {"block:picker": -4, "block:terminal": 0})
        rex = self.zoom(ok=True, zoom=zoom)
        self.assertEqual(rex.zoomed, {"block:picker": -4})

    def test_minimum_zoom_handles_rexs_limit_and_continues(self):
        for start in (0, -12):
            with self.subTest(start=start):
                rex = self.zoom(ok=True, zoom={"picker": None, "agy": -2},
                                initial={"block:picker": start}, minimum=-12)
                self.assertEqual(rex.zoomed, {"block:picker": -12, "block:agy": -2})
                self.assertEqual(rex.focus, "block:terminal")

    def test_zoom_without_remote_control_moves_no_focus(self):
        rex = self.zoom(refuse=True)
        self.assertFalse(any(c[0] == "focus" for c in rex.calls))

    def test_zoom_stops_outside_the_layout(self):
        self.assertEqual(self.zoom(start="block:else").zoomed, {})
        rex = self.zoom(wander="block:else")
        self.assertEqual(rex.zoomed, {})
        self.assertEqual(rex.focus, "block:else")   # the user's own move is left alone

    def test_zoom_stops_after_one_step_lands_elsewhere(self):
        self.assertEqual(self.zoom(stray="block:else").zoomed, {"block:else": -1})

    def test_block_rect_finds_a_block_deep_in_the_second_half(self):
        leaf = lambda name: {"block_id": name, "rect": [0, 0, 1, 0.5]}
        tree = {"split": {"before": {"split": {"before": leaf("a"), "after": leaf("b")}}, "after": leaf("c")}}
        rex = FakeRex([{"layers": [{"layout": tree}]}])
        self.assertEqual(rex_ai.block_rect(rex, "s", "c"), [0, 0, 1, 0.5])
        self.assertIsNone(rex_ai.block_rect(rex, "s", "missing"))

    def test_dry_run_types_nothing(self):
        rex = FakeRex()
        self.run_main(rex, env={"REXAI_DRY": "1"})
        self.assertEqual(rex.typed, {})


if __name__ == "__main__":
    unittest.main()
