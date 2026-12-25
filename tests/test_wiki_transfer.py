"""Local transfer with a synthetic manifest and inert index bytes."""
import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint.config import Settings
from mint import wiki_transfer as transfer


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        fake = patch.object(transfer, "transfer_root", return_value=folder)
        fake.start()
        self.addCleanup(fake.stop)
        root = folder / "kb"
        self.cfg = Settings(kb_dir=str(root), embed_model="demo", embed_url="https://example.invalid/v1")
        (root / "sources").mkdir(parents=True)
        (root / "sources" / "wiki.md").write_bytes(b"test")
        (root / "sources" / "other.md").write_bytes(b"excluded")
        (root / ".env").write_bytes(b"excluded")
        for item in transfer.CORE:
            (root / item).write_bytes(b"inert")
        entry = dict(embedding_profile=transfer.embedding_profile(self.cfg, 3),
                     source_sha256=hashlib.sha256(b"test").hexdigest())
        (root / "manifest.json").write_text(json.dumps(dict(manifest_version="2",
            total_vectors=2, embed_dim=3, documents={"wiki.md": entry})), encoding="utf-8")

    def test_transfer(self):
        path, digest = transfer.export_wiki(self.cfg)
        with patch("pickle.load", side_effect=AssertionError):
            info, target = transfer.import_wiki(self.cfg, path, digest)
            self.assertEqual(info["vectors"], 2)
            self.assertIsNone(target)
            _, target = transfer.import_wiki(self.cfg, path, digest, install=True)
        self.assertEqual((target / "sources/wiki.md").read_bytes(), b"test")
        self.assertFalse((target / "sources/other.md").exists())
        self.assertFalse((target / ".env").exists())
        self.assertNotEqual(target, self.cfg.kb_path)
        self.assertTrue((self.cfg.kb_path / ".env").exists())

    def test_rejections(self):
        path, digest = transfer.export_wiki(self.cfg)
        for cfg, value in [(self.cfg, "0"*64), (replace(self.cfg, embed_model="other"), digest)]:
            with self.assertRaises(ValueError):
                transfer.import_wiki(cfg, path, value, install=True)
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("extra", b"unexpected")
        with self.assertRaises(ValueError):
            transfer.import_wiki(self.cfg, path, hashlib.sha256(path.read_bytes()).hexdigest(), install=True)
        self.assertFalse(list(path.parent.glob("wiki-*")))
        (self.cfg.kb_path / "sources/wiki.md").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            transfer.export_wiki(self.cfg)


if __name__ == "__main__":
    unittest.main()
