"""Offline bundle manifest integrity and target checks. No real packages or network."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import offline_bundle as bundle


class BundleTest(unittest.TestCase):
    def test_exact_inventory(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bundle, "target"):
            path = Path(tmp)
            wheel = path / "mcp-2.0.0-py3-none-any.whl"
            wheel.write_bytes(b"synthetic mcp")
            (path / "pip-26.1-py3-none-any.whl").write_bytes(b"pip")
            (path / "mcp_types-2.0.0-py3-none-any.whl").write_bytes(b"types")
            bundle.create(path)
            bundle.verify(path)
            self.assertEqual((path / bundle.LOCK).read_text(), "mcp==2.0.0\nmcp-types==2.0.0\n")
            for name in ("unlisted-1.0-py3-none-any.whl", "setup.py"):
                extra = path / name
                extra.write_bytes(b"extra")
                with self.assertRaises(ValueError):
                    bundle.verify(path)
                extra.unlink()
            original = wheel.read_bytes()
            wheel.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                bundle.verify(path)
            wheel.write_bytes(original)
            wheel.unlink()
            with self.assertRaises(ValueError):
                bundle.verify(path)
            wheel.write_bytes(original)
            (path / bundle.LOCK).write_text("mcp==99\n")
            with self.assertRaises(ValueError):
                bundle.verify(path)
            bundle.create(path)
            (path / bundle.MANIFEST).unlink()
            with self.assertRaises(OSError):
                bundle.verify(path)

    def test_incompatible_target(self):
        with patch.object(bundle.platform, "machine", return_value="aarch64"):
            with self.assertRaises(ValueError):
                bundle.target()


if __name__ == "__main__":
    unittest.main()
