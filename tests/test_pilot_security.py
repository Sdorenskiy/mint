"""Regression checks with synthetic data only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class PilotTests(unittest.TestCase):
    def test_private_logging(self):
        import logging
        import tempfile
        from mint.logs import TechnicalFormatter, storage_size
        record = logging.LogRecord("MINT", 40, "test.py", 12, "secret %s", ("private",), None)
        record.exc_text = "secret"
        self.assertNotIn("secret", TechnicalFormatter().format(record))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "info").write_bytes(b"test")
            self.assertEqual(storage_size(root), 4)

    def test_markdown(self):
        from mint.ui.safe_markdown import safe_markdown
        for text in ("![photo](https://example.invalid/a)", "![a][b]", "![photo](//example.invalid/a)"):
            self.assertNotIn("![", safe_markdown(text))
        text = "# Header\n\n| A | B |\n[link](https://example.invalid)"
        self.assertEqual(safe_markdown(text), text)


if __name__ == "__main__":
    unittest.main()
