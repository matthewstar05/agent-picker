import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import agent_picker as picker
import model_catalog as catalog
import provider_defaults as defaults
import settings
import platform_runtime


class CatalogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        change = patch.dict(os.environ, AGENT_PICKER_NO_MODEL_REFRESH="1", AGENT_PICKER_CONFIG=str(Path(folder.name) / "config.json"))
        change.start()
        self.addCleanup(change.stop)
        change = patch.object(catalog, "PATH", Path(folder.name) / "models.json")
        change.start()
        self.addCleanup(change.stop)
        change = patch.object(catalog, "_live", {})
        change.start()
        self.addCleanup(change.stop)

    def agent(self, name):
        return next(a for a in settings.load_agents() if a["name"] == name)

    def test_bundled_models_exist_for_installed_profiles(self):
        data = json.loads((ROOT / "models.json").read_text())
        self.assertEqual(set(data), set(defaults.PROVIDERS))
        for name, rows in data.items():
            self.assertTrue(rows, name)
            self.assertEqual(len({row["id"] for row in rows}), len(rows), name)

    def test_cursor_variants_group_and_preserve_fast(self):
        rows = catalog.cursor_models("Available models\ngrok-4.7-low-fast - Grok Low Fast\ngrok-4.7-high-fast - Grok High Fast\nauto - Auto (default)\nTip: example\n")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], "grok-4.7-fast")
        self.assertEqual(rows[0]["efforts"], ["low", "high"])
        self.assertEqual(rows[0]["variants"]["high"], "grok-4.7-high-fast")
        self.assertEqual(rows[1]["variants"]["provider default"], "auto")

    def test_grok_build_catalog_uses_listed_ids(self):
        output = ("Default model: grok-4.7\n\nAvailable models:\n"
                  "  * grok-4.7 (default)\n  - gpt-6.3-astra\n  - future-model\n"
                  "  - gpt-6.3-astra\n")
        agent = self.agent("Cursor")
        done = subprocess.CompletedProcess([], 0, output, "")
        with patch.object(catalog, "resolve_argv", return_value=["cursor-agent"]), \
                patch.object(catalog.subprocess, "run", return_value=done) as run:
            rows = catalog.fetch(agent)
        self.assertEqual(run.call_args.args[0], ["cursor-agent", "--list-models"])
        self.assertEqual([row["id"] for row in rows], ["grok-4.7", "gpt-6.3-astra", "future-model"])
        self.assertEqual(rows[0]["variants"]["high"], "grok-4.7-high")
        self.assertEqual(rows[0]["variants"]["provider default"], "grok-4.7")
        self.assertEqual(rows[1]["name"], "GPT-6.3 Astra")
        with patch.dict(catalog._live, {"Cursor": rows}):
            menu = defaults.Menu(agent)
            menu.select_model(rows[1])
            self.assertEqual(menu.efforts(), ("provider default",))
            defaults.apply(agent, menu.values)
        self.assertEqual(defaults.option(agent["argv"], ("--model",)), "gpt-6.3-astra")

    def test_codex_refresh_prefers_cli_and_can_fall_back_to_cache(self):
        agent = self.agent("Codex")
        cli = {"models": [{"slug": "gpt-6.3-astra", "visibility": "list",
                           "supported_reasoning_levels": [{"effort": "persistent"}]}]}
        cached = {"models": [{"slug": "gpt-6.2-astra", "visibility": "list"}]}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, CODEX_HOME=folder), \
                patch.object(catalog, "resolve_argv", return_value=["codex"]), \
                patch.object(catalog.subprocess, "run") as run:
            (Path(folder) / "models_cache.json").write_text(json.dumps(cached))
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps(cli), "")
            self.assertEqual(catalog.fetch(agent), [
                {"id": "gpt-6.3-astra", "name": "gpt-6.3-astra", "efforts": ["persistent"]}])
            self.assertEqual(run.call_args.args[0], ["codex", "debug", "models"])
            run.return_value = subprocess.CompletedProcess([], 1, "", "Unknown command")
            self.assertEqual(catalog.fetch(agent)[0]["id"], "gpt-6.2-astra")

    def test_codex_persistent_effort_survives_save_and_reload(self):
        agent = self.agent("Codex")
        menu = defaults.Menu(agent)
        menu.select_model(next(row for row in menu.models() if row["id"] == "gpt-6.3-astra"))
        self.assertIn("persistent", menu.efforts())
        menu.values["effort"] = "persistent"
        defaults.save(agent, menu.values, settings.config_path())
        saved = self.agent("Codex")
        self.assertEqual(defaults.option(saved["argv"], ("-m",)), "gpt-6.3-astra")
        self.assertEqual(defaults.current(saved)["effort"], "persistent")

    def test_claude_account_catalog_beats_published_document(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "published.json").write_text(json.dumps({"document": {"surfaces": {"cc": {"model_selector_config": [
                {"models": [{"id": "claude-opus-5", "name": "Opus 5", "runtime": {"effort_levels": ["low"]}}]}]}}}}))
            effort = {"type": "effort", "effort_options": [{"id": "low"}, {"id": "high"}]}
            (root / "org-ccd.json").write_text(json.dumps({"fetchedAt": 9, "catalog": {"config": {"id": "ccd", "models": [
                {"id": "claude-desktop-only", "name": "Desktop"}]}}}))
            (root / "org-cc.json").write_text(json.dumps({"fetchedAt": 5, "catalog": {"config": {"id": "cc", "models": [
                {"id": "claude-haiku-5-5", "name": "Haiku 5.5", "thinking": effort},
                {"id": "claude-haiku-4-5-20251001", "name": "Haiku 4.5", "thinking": {"type": "none"}}]}}}))
            rows = catalog.claude_models(root)
            self.assertEqual([row["id"] for row in rows], ["claude-haiku-5-5", "claude-haiku-4-5-20251001"])
            self.assertEqual(rows[0]["efforts"], ["low", "high"])
            self.assertEqual(rows[1]["efforts"], [])
            for name in ("org-cc.json", "org-ccd.json"):
                (root / name).unlink()
            self.assertEqual(catalog.claude_models(root)[0]["id"], "claude-opus-5")

    def test_current_custom_model_remains_selectable(self):
        agent = {"name": "Cursor"}
        with tempfile.TemporaryDirectory() as folder, patch.object(catalog, "PATH", Path(folder) / "none"), patch.object(catalog, "_live", {}):
            rows = catalog.options(agent, "my-custom-model")
        self.assertEqual(rows[0]["id"], "my-custom-model")

    def test_model_selection_adjusts_unsupported_effort_and_launches_default(self):
        agent = self.agent("Cursor")
        with patch.dict(os.environ, AGENT_PICKER_NO_MODEL_REFRESH="1"):
            menu = defaults.Menu(agent)
        default = next(row for row in menu.models() if row["id"] == "default")
        menu.select_model(default)
        self.assertEqual(menu.values["effort"], "provider default")
        defaults.apply(agent, menu.values)
        self.assertEqual(defaults.option(agent["argv"], ("--model",)), "default")

    def test_antigravity_gemini_effort_is_the_model(self):
        agent = self.agent("Antigravity")
        self.assertEqual(defaults.current(agent)["model"], "gemini-4-hydrogen-high")
        menu = defaults.Menu(agent)
        ids = [row["id"] for row in menu.models()]
        self.assertIn("gemini-4-hydrogen-low", ids)
        self.assertNotIn("effort", menu.fields())
        menu.handle("left")
        menu.handle("right")
        self.assertEqual(menu.values["model"], "gemini-4-hydrogen-high")
        defaults.apply(agent, dict(menu.values, model="gemini-4-hydrogen-low"))
        self.assertEqual(defaults.option(agent["argv"], ("--model",)), "gemini-4-hydrogen-low")
        self.assertEqual(defaults.option(agent["argv"], ("--effort",)), "")

    def test_deprecated_flash_is_hidden_and_saved_choices_move_to_hydrogen(self):
        agent = self.agent("Antigravity")
        with patch.dict(catalog._live, {"Antigravity": [
                {"id": "gemini-3.8-flash", "name": "Flash", "efforts": ["high"], "variants": {"high": "gemini-3.8-flash-high"}},
                {"id": "gemini-4-hydrogen", "name": "Hydrogen", "efforts": [], "variants": {}}]}):
            self.assertEqual([row["id"] for row in catalog.load_rows(agent)], ["gemini-4-hydrogen"])
        for model, effort, expected in (("gemini-3.8-flash", "high", "gemini-4-hydrogen-high"),
                                        ("gemini-3.8-flash", "provider default", "gemini-4-hydrogen-high"),
                                        ("gemini-3.8-flash-low", "provider default", "gemini-4-hydrogen-low")):
            agent = self.agent("Antigravity")
            defaults.apply(agent, {"model": model, "effort": effort})
            self.assertEqual(defaults.option(agent["argv"], ("--model",)), expected)
            self.assertNotIn("--effort", agent["argv"])
        self.assertIsNone(catalog.replacement("Cursor", "gemini-3.8-flash-high"))

    def test_models_agy_dropped_move_to_hydrogen_and_helium_is_offered(self):
        agent = self.agent("Antigravity")
        ids = [row["id"] for row in catalog.options(agent, "")]
        self.assertIn("gemini-helium-xhigh", ids)
        self.assertIn("gemini-4-hydrogen-high", ids)
        self.assertFalse(any(i.startswith(("gemini-4-neon", "claude-", "gpt-oss")) for i in ids), ids)
        for model, expected in (("gemini-4-neon-xhigh", "gemini-4-hydrogen-xhigh"),
                                ("gemini-4-argon-medium", "gemini-4-hydrogen-medium"),
                                ("gemini-pro-orchestrator", "gemini-4-hydrogen-high"),
                                ("claude-opus-5-5-max", "gemini-4-hydrogen-high")):
            agent = self.agent("Antigravity")
            defaults.apply(agent, {"model": model, "effort": "provider default"})
            self.assertEqual(defaults.option(agent["argv"], ("--model",)), expected)
        self.assertIsNone(catalog.replacement("Antigravity", "gemini-helium-low"))
        self.assertIsNone(catalog.replacement("Cursor", "gemini-4-neon-high"))

    def test_kiro_falls_back_to_its_cli_when_the_account_token_lapsed(self):
        agent = self.agent("Kiro")
        listed = {"models": [{"model_id": "auto", "model_name": "auto"},
                             {"model_id": "claude-opus-5.5", "model_name": "claude-opus-5.5"},
                             {"model_id": "future-kiro-model", "model_name": "Future"}]}
        done = subprocess.CompletedProcess([], 0, json.dumps(listed), "")
        with patch.object(catalog, "resolve_argv", return_value=["kiro-cli"]), \
                patch("kiro_account.models", return_value=[]), \
                patch.object(catalog.subprocess, "run", return_value=done) as run:
            rows = catalog.fetch(agent)
        self.assertEqual(run.call_args.args[0], ["kiro-cli", "chat", "--list-models", "--format", "json"])
        self.assertEqual([row["id"] for row in rows], ["auto", "claude-opus-5.5", "future-kiro-model"])
        self.assertEqual(rows[0]["efforts"], [])
        self.assertIn("max", rows[1]["efforts"])
        self.assertEqual(rows[2]["name"], "Future")
        failed = subprocess.CompletedProcess([], 1, "", "not logged in")
        with patch.object(catalog, "resolve_argv", return_value=["kiro-cli"]), \
                patch("kiro_account.models", return_value=[]), \
                patch.object(catalog.subprocess, "run", return_value=failed):
            self.assertEqual(catalog.fetch(agent), [])

    def test_cursor_gemini_model_has_no_separate_effort(self):
        agent = self.agent("Cursor")
        menu = defaults.Menu(agent)
        row = next(row for row in menu.models() if row["id"] == "gemini-3.8-flash-high")
        menu.select_model(row)
        self.assertNotIn("effort", menu.fields())
        defaults.apply(agent, menu.values)
        self.assertEqual(defaults.option(agent["argv"], ("--model",)), "gemini-3.8-flash-high")

    def test_catalog_efforts_and_model_browser_fit_small_panes(self):
        agent = self.agent("Codex")
        with patch.dict(os.environ, AGENT_PICKER_NO_MODEL_REFRESH="1"):
            menu = defaults.Menu(agent)
        menu.handle("\r")
        self.assertTrue(menu.browsing)
        for cols in (1, 8, 24, 40, 80, 120):
            for rows in (1, 4, 7, 12, 24):
                frame = picker.render_defaults(menu, cols, rows, 0)
                self.assertLessEqual(len(frame), rows)
                self.assertTrue(all(picker.visible_len(line) <= cols for line in frame), (cols, rows))
        self.assertIn("ultra", menu.efforts())

    def test_escape_preserves_a_quick_following_key(self):
        terminal = platform_runtime.Terminal()
        terminal._pending = b""
        incoming = bytearray(b"\x1by")

        def read_byte():
            if terminal._pending:
                value, terminal._pending = terminal._pending[:1], terminal._pending[1:]
                return value
            return bytes([incoming.pop(0)]) if incoming else b""

        with patch.object(terminal, "_byte", side_effect=read_byte), patch.object(terminal, "wait", return_value=True):
            self.assertEqual(terminal.read_key(), "esc")
            self.assertEqual(terminal.read_key(), "y")


if __name__ == "__main__":
    unittest.main()
