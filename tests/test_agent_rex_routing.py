import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import agent_picker
import herdr_ai
import rex_ai


class AgentRexRoutingTests(unittest.TestCase):
    def run_agent(self, arguments=(), rex_result=None, herdr=False):
        environ = {"REX_SESSION": "session:test", "REX_BLOCK": "block:test"}
        if herdr:
            environ.update(HERDR_ENV="1", HERDR_PANE_ID="pane:test")
        with patch.dict(os.environ, environ, clear=True), \
                patch.object(sys, "argv", ["agent", *arguments]), \
                patch.object(sys.stdin, "isatty", return_value=True), \
                patch.object(sys.stdout, "isatty", return_value=True), \
                patch.object(agent_picker.preferences, "get",
                             side_effect={"agent.opens": "workspace", "start": "usage"}.__getitem__), \
                patch.object(herdr_ai, "agent_workspace", side_effect=AssertionError("opened Herdr")), \
                patch.object(rex_ai, "main", return_value=rex_result) as start_rexai, \
                patch.object(agent_picker, "choose", return_value=None) as choose:
            result = agent_picker.main()
        return result, start_rexai, choose

    def test_bare_agent_starts_rexai_even_with_the_herdr_workspace_preference(self):
        result, start_rexai, choose = self.run_agent(rex_result=0)

        self.assertEqual(result, 0)
        start_rexai.assert_called_once_with([], in_place_only=True)
        choose.assert_not_called()

    def test_picker_opens_if_the_rex_pane_is_not_a_usable_single_pane_tab(self):
        result, start_rexai, choose = self.run_agent(rex_result=None)

        self.assertEqual(result, 0)
        start_rexai.assert_called_once_with([], in_place_only=True)
        choose.assert_called_once_with("agents", None)

    def test_existing_herdr_panes_keep_the_selector(self):
        result, start_rexai, choose = self.run_agent(rex_result=0, herdr=True)

        self.assertEqual(result, 0)
        start_rexai.assert_not_called()
        choose.assert_called_once_with(None, None)

    def test_explicit_picker_modes_do_not_start_rexai(self):
        for arguments in (["--picker-usage"], ["--picker-select"], ["--picker-return"]):
            with self.subTest(arguments=arguments):
                result, start_rexai, _ = self.run_agent(arguments, rex_result=0)
                self.assertEqual(result, 0)
                start_rexai.assert_not_called()


if __name__ == "__main__":
    unittest.main()
