"""Regression checks with synthetic data only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class PilotTests(unittest.TestCase):
    def test_markdown(self):
        from mint.ui.safe_markdown import safe_markdown
        for text in ("![photo](https://example.invalid/a)", "![a][b]", "![photo](//example.invalid/a)"):
            self.assertNotIn("![", safe_markdown(text))
        text = "# Header\n\n| A | B |\n[link](https://example.invalid)"
        self.assertEqual(safe_markdown(text), text)


if __name__ == "__main__":
    unittest.main()
