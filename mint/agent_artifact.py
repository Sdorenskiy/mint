"""Local artifact delivery, independent of agent transport.

A private output folder is not an agent sandbox. The caller retains the
configured agent project and permissions; only the returned file is inspected.
"""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import os
import posixpath
from pathlib import Path
import re
import shutil
import stat
import tempfile
from urllib.parse import unquote, urlsplit
import zipfile


FORMATS = ("md", "docx")
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
_ACTIVE = ("vbaproject", "vbadata", "macroenabled", "activex", "oleobject",
           "embeddings", "embeddedpackage", "webextension", "customui", "attachedtemplate",
           "afchunk", "altchunk")


class ArtifactError(Exception):
    """Fixed error categories, never paths or file contents."""


@dataclass(frozen=True)
class ArtifactResult:
    kind: str
    status: str
    data: bytes = b""
    text: str = ""
    digest: str = ""
    cleanup_ok: bool | None = None
    cleanup_path: str = ""  # local UI only, never exported in diagnostics


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise ArtifactError("cancelled")


def _identity(info):
    return info.st_dev, info.st_ino


def _stamp(info):
    return (_identity(info), info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _reparse(info):
    return bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _regular(info):
    return stat.S_ISREG(info.st_mode) and not _reparse(info) and info.st_nlink == 1


def _checked_file(info):
    if not _regular(info):
        raise ArtifactError("unsafe_path")


class ArtifactWorkspace:
    """One private directory and one fixed filename, never selected from model output.

    POSIX uses no-follow opens relative to a checked directory descriptor.
    On Windows, reparse points and identity changes are rejected before/after
    opening. Neither OS can defend against arbitrary code as the same user.
    """
    def __init__(self, kind, *, inputs=()):
        if kind is not None and kind not in FORMATS:
            raise ArtifactError("invalid_format")
        self.kind = kind
        self.inputs = tuple(inputs)
        names = set()
        for name, data in self.inputs:
            if (not re.fullmatch(r"input-[0-9]+\.(?:docx|pdf|md|txt)", name)
                    or name in names or not isinstance(data, bytes) or not data):
                raise ArtifactError("unsafe_path")
            names.add(name)
        self.root = Path(tempfile.mkdtemp(prefix="mint-artifact-"))
        self.path = self.root / ("result." + kind) if kind is not None else None
        self._root_id = _identity(self.root.lstat())
        self._claimed = False
        self._closed = False

    def _check_root(self):
        info = self.root.lstat()
        if (not stat.S_ISDIR(info.st_mode) or _reparse(info)
                or _identity(info) != self._root_id):
            raise ArtifactError("unsafe_path")

    def claim(self):
        """Reserve an unused workspace for exactly one explicit invocation."""
        if self._claimed or self._closed:
            raise ArtifactError("unsafe_path")
        self._check_root()
        if any(self.root.iterdir()):
            raise ArtifactError("unsafe_path")
        # Copies are created only on explicit submission, never on preview.
        # The agent can modify its copies; original bytes remain in MINT memory.
        dir_fd = None
        try:
            if self.inputs and os.name == "posix":
                dir_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                if _identity(os.fstat(dir_fd)) != self._root_id:
                    raise ArtifactError("unsafe_path")
            for name, data in self.inputs:
                self._check_root()
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
                fd = (os.open(name, flags | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
                      if dir_fd is not None else os.open(self.root / name, flags, 0o600))
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
            self._check_root()
        except (OSError, ArtifactError):
            self.close()
            raise
        finally:
            if dir_fd is not None:
                os.close(dir_fd)
        self._claimed = True

    def _read(self, cancel):
        self._check_root()
        # The file must be regular, local, not a link to some other file.
        # Check before opening even on Windows to avoid opening a device.
        before = self.path.lstat()
        _checked_file(before)
        dir_fd = None
        file_fd = None
        try:
            if os.name == "posix":
                dir_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                if _identity(os.fstat(dir_fd)) != self._root_id:
                    raise ArtifactError("unsafe_path")
                file_fd = os.open(self.path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                  dir_fd=dir_fd)
            else:
                file_fd = os.open(self.path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
            opened = os.fstat(file_fd)
            _checked_file(opened)
            if _stamp(before) != _stamp(opened):
                raise ArtifactError("changed")
            chunks = []
            with os.fdopen(file_fd, "rb") as stream:
                file_fd = None
                while True:
                    _cancelled(cancel)
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
                after = os.fstat(stream.fileno())
            self._check_root()
            final = self.path.lstat()
            _checked_file(final)
            if _stamp(opened) != _stamp(after) or _stamp(after) != _stamp(final):
                raise ArtifactError("changed")
            data = b"".join(chunks)
            if len(data) != opened.st_size:
                raise ArtifactError("changed")
            return data
        finally:
            if file_fd is not None:
                os.close(file_fd)
            if dir_fd is not None:
                os.close(dir_fd)

    def collect(self, cancel=None):
        """Return an immutable copy, not a reference to a mutable on-disk file."""
        try:
            if not self._claimed or self._closed or self.kind is None:
                raise ArtifactError("unsafe_path")
            _cancelled(cancel)
            data = self._read(cancel)
            text = artifact_text(self.kind, data, cancel)
            _cancelled(cancel)
            return ArtifactResult(self.kind, "ready", data, text, sha256(data).hexdigest())
        except FileNotFoundError:
            return ArtifactResult(self.kind, "missing")
        except ArtifactError as exc:
            return ArtifactResult(self.kind, str(exc))
        except (OSError, ValueError):
            return ArtifactResult(self.kind, "unreadable")
        except Exception:
            return ArtifactResult(self.kind, "invalid_format")

    def close(self):
        """Best-effort deletion of only the directory originally created here."""
        if self._closed:
            return True
        try:
            self._check_root()
            shutil.rmtree(self.root)
        except FileNotFoundError:
            if os.path.lexists(self.root):
                return False
        except (OSError, ArtifactError):
            return False
        self._closed = True
        self.inputs = ()
        return True

    def __del__(self):
        # Session abandonment: no permanent artifact store. Crash cleanup and
        # remote background work cannot be guaranteed.
        if hasattr(self, "_closed"):
            self.close()


def _active(value):
    return any(token in value.lower() for token in _ACTIVE)


class _CancellableReader:
    def __init__(self, stream, cancel):
        self.stream, self.cancel = stream, cancel

    def read(self, size=-1):
        _cancelled(self.cancel)
        return self.stream.read(size)


def _xml(archive, info, cancel):
    # lxml is already required by python-docx. No network, entity expansion,
    # DTDs, recovery mode, or removal of parser safety protections.
    from lxml import etree
    with archive.open(info) as source:
        root = etree.parse(_CancellableReader(source, cancel), etree.XMLParser(resolve_entities=False, load_dtd=False,
                                                  no_network=True, recover=False))
    if root.docinfo.doctype:
        raise ArtifactError("unsafe_format")
    return root.getroot()


def _paragraph_text(node):
    parts = []
    for item in node.iter():
        if item is node:
            continue
        # A nested paragraph (e.g. textbox) is emitted separately in document order.
        nearest = next(item.iterancestors(_W + "p"), None)
        if node.tag == _W + "p" and nearest is not node:
            continue
        if item.tag in (_W + "t", _A + "t"):
            parts.append(item.text or "")
        elif item.tag == _W + "tab":
            parts.append("\t")
        elif item.tag in (_W + "br", _W + "cr"):
            parts.append("\n")
    return "".join(parts)


def _story(root):
    paragraphs = []
    for node in root.iter():
        if node.tag == _W + "p":
            paragraphs.append(_paragraph_text(node))
        elif node.tag == _A + "p" and next(node.iterancestors(_W + "p"), None) is None:
            paragraphs.append(_paragraph_text(node))
    return "\n".join(paragraphs)


def _internal_target(rel_file, target, names):
    # Resolve OPC internal targets without following URLs or traversing the filesystem.
    # Relationship paths are relative to the owning part, not the _rels folder.
    parsed = urlsplit(target)
    path = unquote(parsed.path)
    if (parsed.scheme or parsed.netloc or parsed.query or not path
            or "\\" in path or "\x00" in path):
        raise ArtifactError("unsafe_format")
    base = "" if rel_file == "_rels/.rels" else posixpath.dirname(posixpath.dirname(rel_file))
    resolved = posixpath.normpath(path.lstrip("/") if path.startswith("/") else posixpath.join(base, path))
    if resolved.startswith("../") or resolved == ".." or resolved not in names:
        raise ArtifactError("invalid_format")
    return resolved


def _docx_text(data, cancel):
    """Validate a regular macro-free Word package; extract logical story text.

    Never extract ZIP paths onto disk, execute Word, or resolve relationships.
    This is structural checking, not antivirus or a page-layout renderer.
    """
    from lxml import etree
    if not data.startswith(b"PK\x03\x04"):
        raise ArtifactError("invalid_format")
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            names = set()
            exact_names = {entry.filename for entry in entries if not entry.is_dir()}
            for info in entries:
                _cancelled(cancel)
                name = info.filename
                parts = name.rstrip("/").split("/")
                if (not name or name != info.orig_filename or any(p in ("", ".", "..") or ":" in p for p in parts)
                        or "\\" in name or name.casefold() in names
                        or stat.S_ISLNK(info.external_attr >> 16)
                        or info.flag_bits & 1 or _active(name)):
                    raise ArtifactError("unsafe_format")
                names.add(name.casefold())
            required = {"[Content_Types].xml", "_rels/.rels", "word/document.xml"}
            if not required.issubset(archive.namelist()):
                raise ArtifactError("invalid_format")
            main_type = False
            main_rel = False
            stories = {}
            for info in entries:
                _cancelled(cancel)
                name = info.filename
                if info.is_dir():
                    continue
                if name.lower().endswith((".xml", ".rels")):
                    root = _xml(archive, info, cancel)
                    if name == "[Content_Types].xml":
                        if root.tag != _CT + "Types":
                            raise ArtifactError("invalid_format")
                        overrides = set()
                        for element in root:
                            part_name = element.get("PartName")
                            if part_name:
                                if part_name.casefold() in overrides:
                                    raise ArtifactError("invalid_format")
                                overrides.add(part_name.casefold())
                            content_type = element.get("ContentType", "")
                            if _active(content_type):
                                raise ArtifactError("unsafe_format")
                            if element.get("PartName") == "/word/document.xml" and content_type == _MAIN:
                                main_type = True
                    elif name.lower().endswith(".rels"):
                        if root.tag != _REL + "Relationships":
                            raise ArtifactError("invalid_format")
                        relation_ids = set()
                        for element in root:
                            if not isinstance(element.tag, str):
                                continue
                            if element.tag != _REL + "Relationship":
                                raise ArtifactError("invalid_format")
                            rid = element.get("Id")
                            if not rid or rid in relation_ids:
                                raise ArtifactError("invalid_format")
                            relation_ids.add(rid)
                            relation = element.get("Type", "")
                            target = element.get("Target", "")
                            mode = element.get("TargetMode", "Internal")
                            if _active(relation) or (mode == "Internal" and _active(target)):
                                raise ArtifactError("unsafe_format")
                            if mode != "Internal":
                                # Ordinary click-to-open web/mail references are
                                # preserved, but linked resources are not accepted.
                                if (mode != "External" or not relation.endswith("/hyperlink")
                                        or urlsplit(target).scheme.lower() not in ("http", "https", "mailto")):
                                    raise ArtifactError("unsafe_format")
                            else:
                                resolved = _internal_target(name, target, exact_names)
                                if (name == "_rels/.rels" and relation.endswith("/officeDocument")
                                        and resolved == "word/document.xml"):
                                    main_rel = True
                    elif name == "word/document.xml":
                        if root.tag != _W + "document" or root.find(_W + "body") is None:
                            raise ArtifactError("invalid_format")
                    if name.casefold().startswith("word/") or (isinstance(root.tag, str) and root.tag.startswith(_W)):
                        if any(node.tag in (_W + "object", _W + "altChunk", _W + "control")
                               for node in root.iter()):
                            raise ArtifactError("unsafe_format")
                        # Reject potentially active Word fields even if split
                        # into multiple runs. PAGE/TOC/REF etc. remain allowed.
                        fields = [n.text or "" for n in root.iter(_W + "instrText")]
                        fields += [n.get(_W + "instr", "") for n in root.iter(_W + "fldSimple")]
                        dangerous = r"(?i)\b(?:DDEAUTO|DDE|INCLUDETEXT|INCLUDEPICTURE|LINK|IMPORT|DATABASE)\b"
                        if re.search(dangerous, "".join(fields)) or any(
                                re.search(dangerous, field) for field in fields):
                            raise ArtifactError("unsafe_format")
                        if name == "word/document.xml" or root.tag in (
                                _W + "hdr", _W + "ftr", _W + "footnotes", _W + "endnotes", _W + "comments"):
                            stories[name] = _story(root)
                else:
                    # CRC-check other parts incrementally, without extracting.
                    with archive.open(info) as stream:
                        while stream.read(65536):
                            _cancelled(cancel)
            if not main_type or not main_rel:
                raise ArtifactError("invalid_format")
            _cancelled(cancel)
            text = "\n\n".join([stories["word/document.xml"]] +
                               [stories[name] for name in sorted(stories) if name != "word/document.xml"])
            if not text.strip():
                raise ArtifactError("empty")
            return text
    except ArtifactError:
        raise
    except (zipfile.BadZipFile, etree.XMLSyntaxError, KeyError, RuntimeError,
            NotImplementedError, ValueError, OSError):
        raise ArtifactError("invalid_format") from None


def artifact_text(kind, data, cancel=None):
    _cancelled(cancel)
    if not data:
        raise ArtifactError("empty")
    if kind == "docx":
        return _docx_text(data, cancel)
    if kind != "md":
        raise ArtifactError("invalid_format")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise ArtifactError("invalid_format") from None
    if any(ord(ch) < 32 and ch not in "\t\r\n" for ch in text):
        raise ArtifactError("invalid_format")
    if not text.strip():
        raise ArtifactError("empty")
    return text
