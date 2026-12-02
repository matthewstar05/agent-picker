import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import bloom
import preferences
import rex_theme
import themes

REAL_PERFORM = rex_theme.perform


class RexThemeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.theme, self.refuse, self.calls = "merino-dark", None, []
        for target, name, value in (
                (bloom, "SUPPORTED", True),
                (preferences, "PATH", Path(self.tmp.name) / "preferences.json"),
                (preferences, "_values", None), (preferences, "_stamp", None), (preferences, "_checked", 0.0),
                (preferences, "SETTINGS", list(preferences.SETTINGS)),
                (rex_theme, "_retry_at", 0.0), (rex_theme, "perform", self.perform),
                (rex_theme, "selected", lambda: self.theme)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.dict(os.environ, {"REX_BLOCK": "block:me"})
        patcher.start()
        self.addCleanup(patcher.stop)
        bloom.register()

    def perform(self, action, arg):
        self.calls.append((action, arg))
        if self.refuse:
            return self.refuse
        self.theme = "custom-ours" if action == "client.theme.import" else arg.split("=", 1)[1]
        return None

    def file(self):
        return (rex_theme.folder() / rex_theme.NAME).read_text(encoding="utf-8").splitlines()

    def test_nothing_happens_while_off_or_outside_rex(self):
        self.assertFalse(rex_theme.sync())
        preferences.put(bloom.COLORS.key, True)
        with patch.dict(os.environ):
            for name in ("REX_BLOCK", "REX_SESSION", "TERM_PROGRAM"):
                os.environ.pop(name, None)
            self.assertFalse(rex_theme.sync())
        self.assertEqual(self.calls, [])
        self.assertFalse(rex_theme.folder().exists())

    def test_picker_starts_one_theme_worker_only_in_rex(self):
        import usage_panel
        with patch.object(usage_panel, "_rex_theme_changed", None), \
                patch.object(usage_panel.threading, "Thread") as thread, \
                patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(usage_panel.start_rex_theme())
            thread.assert_not_called()
            os.environ["REX_BLOCK"] = "block:me"
            wake = usage_panel.start_rex_theme()
            self.assertIsNotNone(wake)
            self.assertIs(usage_panel.start_rex_theme(), wake)
            thread.assert_called_once_with(target=usage_panel.watch_rex_theme, args=(wake,), daemon=True)
            thread.return_value.start.assert_called_once()

    def test_asking_rex_never_starts_it(self):
        with patch.object(rex_theme.subprocess, "run", side_effect=OSError("no rex")) as run:
            self.assertEqual(REAL_PERFORM("client.theme.import", "path=x"), "no rex")
        self.assertIn("--autostart=false", run.call_args[0][0])

    def test_text_is_the_color_fs_labels_folders_with(self):
        import fs_browser
        themes.reload(force=True)
        custom = {"name": "custom", "stops": [(100, 120, 180), (120, 150, 200)]}
        for theme in themes.THEMES + [custom]:
            with self.subTest(theme=theme["name"]), patch.object(themes, "get", return_value=theme), \
                    patch.object(themes, "stops", return_value=theme["stops"]):
                expected = fs_browser.filename_color(theme["name"], kind="folder")
                if theme["name"] == "rainbow":
                    self.assertIsNone(rex_theme.label("rainbow"))
                else:
                    self.assertEqual(rex_theme.label(theme["name"]), expected)

    def test_everything_stays_readable(self):
        themes.reload(force=True)
        for theme in themes.THEMES:
            stops = theme["stops"]
            for tint in (True, False):
                with self.subTest(theme=theme["name"], tint=tint):
                    colors, palette = rex_theme.vivid({"stops": stops, "tint": tint}, rex_theme.label(theme["name"]))
                    rgb = {k: bloom.rgb(v) for k, v in colors.items()}
                    self.assertLess(max(rgb["background"]), 20)
                    self.assertEqual(rgb["cursor-text"], rgb["background"])
                    self.assertGreaterEqual(rex_theme.contrast(rgb["foreground"], rgb["background"]), 7)
                    self.assertGreaterEqual(
                        rex_theme.contrast(rgb["selection-foreground"], rgb["selection-background"]), 4.4)
                    for value in palette[1:7] + palette[9:15]:
                        self.assertGreaterEqual(rex_theme.contrast(bloom.rgb(value), rgb["background"]), 4.9)
                    self.assertGreaterEqual(rex_theme.contrast(bloom.rgb(palette[8]), rgb["background"]), 3.4)

    def test_matrix_vapor_and_ember_have_their_own_backgrounds(self):
        preferences.put(bloom.COLORS.key, True)
        for name, background, text in (("matrix", "#000000", "#00ff41"), ("vapor", "#000000", "#ff7dd0"),
                                       ("ember", "#080201", "#ffd45b"), ("latte", "#110803", "#f3be83"),
                                       ("christmas", "#0b1107", "#b0f57f")):
            preferences.put("usage.theme", name)
            self.assertTrue(rex_theme.sync())
            self.assertIn(f"background = {background}", self.file())
            self.assertIn(f"foreground = {text}", self.file())

    def test_rex_text_setting_keeps_white(self):
        preferences.put(bloom.COLORS.key, True)
        preferences.put("usage.theme", "matrix")
        rex_theme.sync()
        green = bloom.hexa(rex_theme.label("matrix"))
        for line in (f"foreground = {green}", f"palette = 7={green}", f"palette = 15={green}"):
            self.assertIn(line, self.file())
        preferences.put(bloom.REX_TEXT.key, "white")
        self.assertTrue(rex_theme.sync())
        self.assertIn("foreground = " + bloom.GHOSTTY["foreground"], self.file())

    def test_themes_without_color_stay_black_and_white(self):
        for name in ("brand", "rainbow", "mono"):
            want = {"stops": themes.stops(name), "tint": True}
            colors, palette = rex_theme.vivid(want)
            self.assertEqual(colors, bloom.MONO_GHOSTTY)
            for index, value in bloom.MONO_PALETTE.items():
                self.assertEqual(palette[index], value)
            self.assertIn(rex_theme.label(name), (None, (255, 255, 255)))

    def test_follows_the_usage_theme_without_the_picture(self):
        preferences.put(bloom.ENABLED.key, True)
        preferences.put("usage.theme", "ocean")
        self.assertTrue(rex_theme.sync())
        self.assertFalse(rex_theme.sync())      # a second look changes nothing
        colors, palette = rex_theme.vivid({"stops": themes.stops("ocean"), "tint": True}, rex_theme.label("ocean"))
        for key, value in colors.items():
            self.assertIn(f"{key} = {value}", self.file())
        self.assertIn(f"palette = 4={palette[4]}", self.file())
        self.assertFalse([line for line in self.file() if "image" in line])
        preferences.put("usage.theme", "matrix")
        self.assertTrue(rex_theme.sync())
        self.assertIn("background = #000000", self.file())
        self.assertEqual([action for action, _ in self.calls], ["client.theme.import"] * 2)
        self.assertEqual(len({path for _, path in self.calls}), 1)     # one name, so Rex replaces it

    def test_off_selects_the_theme_from_before(self):
        preferences.put(bloom.COLORS.key, True)
        rex_theme.sync()
        preferences.put("usage.theme", "ocean")
        rex_theme.sync()
        preferences.put(bloom.COLORS.key, False)
        self.assertTrue(rex_theme.sync())
        self.assertEqual(self.theme, "merino-dark")
        self.assertFalse(rex_theme.sync())

    def test_sync_uses_latest_theme_when_another_screen_has_the_lock(self):
        preferences.put(bloom.COLORS.key, True)
        preferences.put("usage.theme", "ember")

        def acquire(*args):
            # Another process wrote a new preference while this screen waited.
            path = preferences.PATH
            path.write_text(path.read_text().replace('"ember"', '"christmas"'), encoding="utf-8")

        with patch.object(rex_theme, "flock", side_effect=acquire):
            self.assertTrue(rex_theme.sync())
        self.assertIn("background = #0b1107", self.file())
        self.assertEqual(len(self.calls), 1)

    def test_a_theme_picked_in_rex_stays(self):
        preferences.put(bloom.COLORS.key, True)
        rex_theme.sync()
        self.theme = "coastal-dark"
        self.assertFalse(rex_theme.sync())
        preferences.put(bloom.COLORS.key, False)
        rex_theme.sync()
        self.assertEqual(self.theme, "coastal-dark")

    def test_refusal_waits_then_tries_again_and_shows_why(self):
        self.refuse = "Turn on Remote Control"
        preferences.put(bloom.COLORS.key, True)
        self.assertFalse(rex_theme.sync())
        self.assertFalse(rex_theme.sync())
        self.assertEqual(len(self.calls), 1)
        self.assertIn("Turn on Remote Control", rex_theme.status()[0])
        self.refuse, rex_theme._retry_at = None, 0.0
        self.assertTrue(rex_theme.sync())
        self.assertEqual(rex_theme.status(), ["  Rex theme: Agent Picker"])


if __name__ == "__main__":
    unittest.main()
