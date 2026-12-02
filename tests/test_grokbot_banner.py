import io
import os
import re
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import grokbot as cli
from star_input import visible_width


class Screen(io.StringIO):
    def isatty(self):
        return True


class GrokBotBannerTests(unittest.TestCase):
    def banner(self, columns):
        out = Screen()
        with patch("shutil.get_terminal_size", return_value=os.terminal_size((columns, 30))):
            cli.banner(str(ROOT), out=out)
        return out.getvalue().replace("\r", "").split("\n")

    def test_a_narrow_pane_wraps_the_intro_and_tips_instead_of_cutting_them(self):
        for columns in (50, 30, 20):
            lines = self.banner(columns)
            self.assertTrue(all(visible_width(line) <= columns - 1 for line in lines), columns)
            text = " ".join(" ".join(line.split()) for line in lines)
            plain = re.sub(r"\x1b\[[0-9;]*m", "", text)
            self.assertNotIn("…", plain[plain.index("To get"):])
            self.assertIn("one of these commands:", " ".join(plain.split()))
            for name, desc in cli.TIPS:
                self.assertIn(name + " - " + desc, " ".join(plain.split()))

    def test_tip_descriptions_line_up_after_the_dash(self):
        lines = [re.sub(r"\x1b\[[0-9;]*m", "", line) for line in self.banner(30)]
        at = next(n for n, line in enumerate(lines) if line.startswith("  /goal - "))
        self.assertEqual(lines[at + 1], " " * len("  /goal - ") + "a task is done")


if __name__ == "__main__":
    unittest.main()
