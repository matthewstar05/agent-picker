"""agy gets its model from session settings, so it never warns the flag is unknown."""

import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import agy_model
import model_catalog
import session_refresh

AGY = {"name": "Antigravity"}
ROWS = [{"id": "gemini-4-hydrogen", "name": "Gemini 4 Hydrogen", "efforts": ["low", "high"],
         "variants": {"low": "gemini-4-hydrogen-low", "high": "gemini-4-hydrogen-high"},
         "labels": {"gemini-4-hydrogen-low": "Gemini 4 Hydrogen (Low)",
                    "gemini-4-hydrogen-high": "Gemini 4 Hydrogen (High)"}}]


class AgyModelTests(unittest.TestCase):
    def setUp(self):
        live = patch.dict(model_catalog._live, {"Antigravity": ROWS})
        live.start()
        self.addCleanup(live.stop)

    def test_known_model_moves_into_session_settings(self):
        argv = ["/bin/agy", "--model", "gemini-4-hydrogen-high", "--dangerously-skip-permissions"]
        out = agy_model.prepare(AGY, argv)
        self.assertEqual(out, ["/bin/agy", "--settings", json.dumps({"model": "Gemini 4 Hydrogen (High)"}),
                               "--dangerously-skip-permissions"])
        self.assertEqual(agy_model.prepare(AGY, out), out)   # idempotent

    def test_equals_form_and_other_options_are_kept(self):
        argv = ["agy", "--agent", "x", "--model=gemini-4-hydrogen-low", "--add-dir", "/d"]
        self.assertEqual(agy_model.prepare(AGY, argv),
                         ["agy", "--settings", '{"model": "Gemini 4 Hydrogen (Low)"}', "--agent", "x", "--add-dir", "/d"])

    def test_unlisted_model_keeps_the_flag(self):
        argv = ["agy", "--model", "claude-sonnet-4-6"]
        self.assertEqual(agy_model.prepare(AGY, argv), argv)

    def test_print_runs_user_settings_and_other_providers_are_untouched(self):
        for agent, argv in ((AGY, ["agy", "-p", "hi", "--model", "gemini-4-hydrogen-high"]),
                            (AGY, ["agy", "--settings", "{}", "--model", "gemini-4-hydrogen-high"]),
                            ({"name": "Cursor"}, ["cursor", "--model", "gemini-4-hydrogen-high"]),
                            (dict(AGY, native_gemini=True), ["gemini", "--model", "gemini-4-hydrogen-high"])):
            self.assertEqual(agy_model.prepare(agent, argv), argv)

    def test_bundled_catalog_labels_the_default_model(self):
        with patch.dict(model_catalog._live, {"Antigravity": []}), \
                patch.object(model_catalog, "cached_entry", return_value={}):
            self.assertEqual(agy_model.label("gemini-4-hydrogen-high"), "Gemini Hydrogen (High)")
            self.assertEqual(agy_model.label("gemini-helium-xhigh"), "Gemini Helium (XHigh)")
            self.assertIsNone(agy_model.label("gemini-9-unknown"))

    def test_fetch_records_agy_labels(self):
        output = ("Fetching available models...\ngemini-4-hydrogen-high\tGemini 4 Hydrogen (High)\n"
                  "gemini-4-hydrogen-xhigh\tGemini 4 Hydrogen (XHigh)\n")
        done = subprocess.CompletedProcess([], 0, output, "")
        with patch.object(model_catalog, "resolve_argv", return_value=["/bin/agy"]), \
                patch.object(model_catalog.subprocess, "run", return_value=done):
            rows = model_catalog.fetch(AGY)
        self.assertEqual(rows[0]["labels"], {"gemini-4-hydrogen-high": "Gemini 4 Hydrogen (High)",
                                             "gemini-4-hydrogen-xhigh": "Gemini 4 Hydrogen (XHigh)"})
        self.assertEqual(rows[0]["variants"]["xhigh"], "gemini-4-hydrogen-xhigh")

    def test_refresh_keeps_the_session_settings(self):
        argv = agy_model.prepare(AGY, ["agy", "--model", "gemini-4-hydrogen-high", "--dangerously-skip-permissions"])
        resumed = session_refresh.resume_argv("Antigravity", argv, "abc")
        self.assertIn('{"model": "Gemini 4 Hydrogen (High)"}', resumed)
        self.assertEqual(resumed[-2:], ["--conversation", "abc"])


if __name__ == "__main__":
    unittest.main()
