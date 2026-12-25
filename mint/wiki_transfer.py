"""Local transfer of trusted snapshots. No deserialization of pickle or FAISS here."""
import hashlib
import json
import re
import tempfile
import uuid
import zipfile
from pathlib import Path

from .kb import (KB_FAISS, KB_META, KB_PARENTS, KB_MANIFEST, KB_BM25, AUTO_GLOSSARY_FILE,
                 KB_SOURCES_DIR, embedding_profile, kb_write_lock)
from .version import MINT_VERSION
from .wiki_mcp import _name_ok, _source_hash

CORE = {KB_FAISS, KB_META, KB_PARENTS, KB_MANIFEST}
OPTIONAL = {KB_BM25, AUTO_GLOSSARY_FILE}
INFO = "mint-transfer.json"


def _stream(source, target=None):
    digest = hashlib.sha256()
    for chunk in iter(lambda: source.read(1024 * 1024), b""):
        digest.update(chunk)
        if target is not None:
            target.write(chunk)
    return digest.hexdigest()


def _inventory(cfg, manifest):
    if not isinstance(manifest, dict) or manifest.get("manifest_version") != "2":
        raise ValueError("manifest")
    docs = manifest.get("documents")
    dim = manifest.get("embed_dim")
    count = manifest.get("total_vectors")
    if not isinstance(docs, dict) or not docs or type(dim) is not int or dim <= 0 or type(count) is not int or count <= 0:
        raise ValueError("index")
    profile = embedding_profile(cfg, dim)
    originals = {}
    for name, entry in docs.items():
        if not _name_ok(name) or not isinstance(entry, dict) or not _source_hash(entry):
            raise ValueError("original")
        if entry.get("embedding_profile") != profile:
            raise ValueError("profile")
        originals[KB_SOURCES_DIR + "/" + name] = _source_hash(entry)
    return originals


def transfer_root():
    folder = Path.home() / ".mint" / "wiki-transfer"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink():
        raise ValueError("folder")
    return folder


def export_wiki(cfg):
    root = cfg.kb_path
    folder = transfer_root()
    if not root.is_dir() or (root / KB_SOURCES_DIR).is_symlink():
        raise ValueError("folder")
    with kb_write_lock(cfg), tempfile.TemporaryDirectory(dir=folder) as tmp:
        manifest_path = root / KB_MANIFEST
        if manifest_path.is_symlink():
            raise ValueError("manifest")
        raw = manifest_path.read_bytes()
        manifest = json.loads(raw)
        originals = _inventory(cfg, manifest)
        files = CORE | originals.keys() | {n for n in OPTIONAL if (root / n).exists()}
        hashes = {}
        archive = Path(tmp) / "transfer.zip"
        with zipfile.ZipFile(archive, "x") as z:
            for name in sorted(files):
                path = root / name
                if path.is_symlink() or not path.is_file():
                    raise ValueError("file")
                with path.open("rb") as src, z.open(name, "w", force_zip64=True) as dst:
                    hashes[name] = _stream(src, dst)
                if name in originals and hashes[name] != originals[name]:
                    raise ValueError("original")
            if hashes[KB_MANIFEST] != hashlib.sha256(raw).hexdigest():
                raise ValueError("changed")
            z.writestr(INFO, json.dumps(dict(version=1, mint=MINT_VERSION, files=hashes)))
        archive.chmod(0o600)
        with archive.open("rb") as f:
            digest = _stream(f)
        output = folder / ("mint-wiki-" + uuid.uuid4().hex + ".zip")
        archive.rename(output)
        return output, digest


def import_wiki(cfg, archive, expected, *, install=False):
    """Require an independently authenticated archive digest before interpreting any data."""
    if not re.fullmatch("[a-fA-F0-9]{64}", expected):
        raise ValueError("digest")
    folder = transfer_root()
    if archive.parent != folder or archive.suffix.lower() != ".zip" or archive.is_symlink() or not archive.is_file():
        raise ValueError("archive")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp) / "wiki"
        copy = Path(tmp) / "snapshot"
        with archive.open("rb") as src, copy.open("xb") as dst:
            if _stream(src, dst) != expected.lower():
                raise ValueError("digest")
        with zipfile.ZipFile(copy) as z:
            names = set(z.namelist())
            if len(names) != len(z.infolist()) or not CORE | {INFO} <= names:
                raise ValueError("inventory")
            if any(i.compress_type != zipfile.ZIP_STORED or i.file_size != i.compress_size for i in z.infolist()):
                raise ValueError("format")
            meta = json.loads(z.read(INFO))
            if not isinstance(meta, dict) or meta.get("version") != 1 or not isinstance(meta.get("files"), dict):
                raise ValueError("metadata")
            manifest = json.loads(z.read(KB_MANIFEST))
            originals = _inventory(cfg, manifest)
            if names != CORE | {INFO} | originals.keys() | (names & OPTIONAL) or set(meta["files"]) != names - {INFO}:
                raise ValueError("inventory")
            if install:
                (stage / KB_SOURCES_DIR).mkdir(parents=True, mode=0o700)
            for name in sorted(names - {INFO}):
                with z.open(name) as src:
                    if install:
                        with (stage / name).open("xb") as dst:
                            digest = _stream(src, dst)
                    else:
                        digest = _stream(src)
                if digest != meta["files"][name] or (name in originals and digest != originals[name]):
                    raise ValueError("checksum")
        output = None
        if install:
            output = folder / ("wiki-" + uuid.uuid4().hex)
            stage.chmod(0o700)
            stage.rename(output)
        return dict(version=meta.get("mint"), model=cfg.embed_model, documents=len(originals),
                    vectors=manifest["total_vectors"], dimension=manifest["embed_dim"]), output
