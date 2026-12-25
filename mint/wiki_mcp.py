"""Optional, local stdio access to one trusted MINT knowledge base.

No model-selected paths, write tools, new index or generation calls. The
operator selects the KB and optionally narrows the source scope at launch.
"""
import argparse
from collections import OrderedDict
from contextlib import contextmanager, redirect_stdout
from dataclasses import replace
from hashlib import sha256
import json
import logging
import os
from pathlib import Path, PureWindowsPath
import re
import sys
from threading import RLock
from time import perf_counter

from .config import APP_DIR, load_settings
from . import wiki_metrics
from .kb import (AUTO_GLOSSARY_FILE, KB_BM25, KB_FAISS, KB_MANIFEST, KB_META,
                 KB_PARENTS, KB_SOURCES_DIR, kb_write_lock, load_kb_snapshot,
                 source_path)
from .limits import detect_server_info, resolve_model_limits, resolve_settings
from .parsing import document_to_markdown
from .prompts import set_profile
from .search import search_parent_child
from .services import apply_tls_policy

# Memory retention budget, not a document/answer limit. Large texts are served uncached.
_READ_CACHE_BYTES = 64 * 1024 * 1024
_MAX_FILE_BYTES = 64 * 1024 * 1024
_MAX_RESULT_BYTES = 128 * 1024
_MAX_READ_CHARS = 20000
_MAX_LIST = 100
_MAX_QUERY_CHARS = 2000
_REVISION_FILES = (KB_MANIFEST, KB_FAISS, KB_META, KB_PARENTS, KB_BM25, AUTO_GLOSSARY_FILE)


class WikiError(ValueError):
    """Safe tool error, without local paths, secrets or arbitrary parser output."""

    def __init__(self, message, code="wiki_error"):
        super().__init__(message)
        self.code = code


def _name_ok(name):
    return (isinstance(name, str) and 0 < len(name) <= 255 and name not in {".", ".."}
            and not any(c in name for c in "/\\:\x00")
            and not any(ord(c) < 32 for c in name)
            and PureWindowsPath(name).name == name
            and Path(name).suffix.lower() in {".md", ".txt", ".docx", ".pdf"})


def _source_hash(entry):
    digest = entry.get("source_sha256")
    return digest if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) else None


def _elapsed_ms(start):
    return round((perf_counter() - start) * 1000, 3)


def _integer(value, lo, hi, parameter="value"):
    if type(value) is not int or not lo <= value <= hi:
        raise WikiError(f"{parameter} must be an integer between {lo} and {hi}", "invalid_argument")
    return value


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"))


def _stat_token(path):
    try:
        st = path.stat()
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    except FileNotFoundError:
        return None


class WikiAccess:
    """Read-only tool implementation independent of the optional MCP SDK."""

    def __init__(self, cfg, sources=None, top_k=4):
        root = cfg.kb_path
        if not root.is_absolute() or not root.is_dir():
            raise WikiError("Select an existing absolute MINT knowledge base")
        self.cfg = replace(cfg, kb_dir=str(root.resolve()))
        self.top_k = _integer(top_k, 1, 12, "operator top_k")
        with kb_write_lock(self.cfg):
            try:
                self._token = self._revision()
                raw = (self.cfg.kb_path / KB_MANIFEST).read_bytes()
                docs = json.loads(raw).get("documents")
                if not isinstance(docs, dict):
                    raise ValueError()
                self.documents = {n: d for n, d in docs.items()
                                  if _name_ok(n) and isinstance(d, dict)}
                if self._revision() != self._token:
                    raise WikiError("Knowledge base changed; restart the MCP server", "kb_changed")
            except (OSError, UnicodeError, ValueError, AttributeError):
                raise WikiError("Cannot open an indexed MINT knowledge base manifest") from None
        if sources is not None and (not sources or any(n not in self.documents for n in sources)):
            raise WikiError("An operator-selected document is missing from the manifest")
        self.allowed = sorted(self.documents if sources is None else set(sources))
        self._allowed_set = frozenset(self.allowed)
        self._missing_hash = sum(self._hash(name) is None for name in self.allowed)
        # Scoped to this access instance and its pinned KB revision; never persisted.
        # Serialize cache access even when rejecting a stale KB before opening
        # the existing cross-process KB lock.
        self._access_lock = RLock()
        self._read_cache = OrderedDict()
        self._read_cache_bytes = 0
        self.revision = sha256(raw + repr(self._token).encode("utf-8")).hexdigest()

    def _revision(self):
        return tuple(_stat_token(self.cfg.kb_path / n) for n in _REVISION_FILES)

    @contextmanager
    def _guard(self):
        # On Linux the existing MINT lock coordinates with index publication.
        # It is reentrant when the search loads its snapshot. Also reject any
        # observed changes (e.g. another process on Windows). No KB data writes.
        with self._access_lock:
            # Do not acquire/create a lock in a removed/replaced KB directory.
            self._check_revision()
            with kb_write_lock(self.cfg):
                self._check_revision()
                yield
                self._check_revision()

    def _check_revision(self):
        if self._revision() != self._token:
            self._read_cache.clear()
            self._read_cache_bytes = 0
            raise WikiError("Knowledge base changed; restart the MCP server", "kb_changed")

    def _evict_read(self, key):
        if key in self._read_cache:
            self._read_cache_bytes -= sys.getsizeof(self._read_cache.pop(key))

    def _remember_read(self, key, text):
        size = sys.getsizeof(text)
        if size > _READ_CACHE_BYTES:
            return
        while self._read_cache and self._read_cache_bytes + size > _READ_CACHE_BYTES:
            self._evict_read(next(iter(self._read_cache)))
        self._read_cache[key] = text
        self._read_cache_bytes += size

    def _hash(self, source):
        return _source_hash(self.documents.get(source, {}))

    def _original(self, source, *, contents=False):
        """Verify the exact original bytes, never resolve an agent-supplied path."""
        if source not in self._allowed_set or not self._hash(source):
            raise WikiError("Document unavailable or missing indexed source hash; select a verified source from list_documents", "source_unavailable")
        folder = self.cfg.kb_path / KB_SOURCES_DIR
        path = source_path(self.cfg, source)
        try:
            if (folder.is_symlink() or path.is_symlink()
                    or path.resolve(strict=True).parent != folder.resolve(strict=True)
                    or not path.is_file()):
                raise WikiError("Original unavailable; select another verified source", "source_unavailable")
            digest = sha256()
            size = 0
            chunks = [] if contents else None
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    size += len(block)
                    if size > _MAX_FILE_BYTES:
                        raise WikiError("Original exceeds the configured 64 MiB limit", "source_too_large")
                    digest.update(block)
                    if contents:
                        chunks.append(block)
            if digest.hexdigest() != self._hash(source):
                raise WikiError("Original differs from the indexed revision; ask the operator to refresh the index", "source_changed")
            return b"".join(chunks) if contents else digest.hexdigest()
        except OSError:
            raise WikiError("Original unavailable; select another verified source", "source_unavailable") from None

    def list_documents(self, offset=0, limit=50):
        """Page through indexed document names and metadata without reading original files."""
        _integer(offset, 0, len(self.allowed), "offset")
        _integer(limit, 1, _MAX_LIST, "limit")
        with self._guard():
            names = self.allowed[offset:offset + limit]
            rows = []
            for name in names:
                entry = self.documents[name]
                rows.append({"source": name, "source_sha256": self._hash(name),
                             "format": Path(name).suffix.lower()[1:],
                             "indexed_at": str(entry.get("indexed_at") or "")[:100],
                             "hash_recorded": self._hash(name) is not None})
            end = offset + len(rows)
            return {"kb_revision": self.revision, "total": len(self.allowed), "documents": rows,
                    "next_offset": end if end < len(self.allowed) else None,
                    "unverified_documents": self._missing_hash,
                    "warnings": self._hash_warnings()}

    def _hash_warnings(self):
        return ([{"code": "missing_source_hash",
                  "message": f"{self._missing_hash} scoped documents lack a valid indexed source hash; "
                             "excluded from search and reading. Ask the operator to refresh the index."}]
                if self._missing_hash else [])

    def read_document(self, source, offset=0, limit=_MAX_READ_CHARS):
        """Read a verified original as Markdown, using character offsets for long documents."""
        _integer(offset, 0, 100_000_000, "offset")
        _integer(limit, 1, _MAX_READ_CHARS, "limit")
        if not _name_ok(source):
            raise WikiError("Use a document name from list_documents or search, not a path", "invalid_source")
        with self._guard():
            key = (source, self._hash(source))
            cached = key in self._read_cache
            start = perf_counter()
            try:
                # Even on a hit re-read and hash ALL original bytes. Stat/mtime
                # alone cannot certify an original. No cached text on error.
                data = self._original(source, contents=not cached)
            except Exception:
                self._evict_read(key)
                raise
            verification_ms = _elapsed_ms(start)
            conversion_ms = 0.0
            if cached:
                text = self._read_cache[key]
                self._read_cache.move_to_end(key)
            else:
                start = perf_counter()
                try:
                    text = document_to_markdown(source, data)
                    if not isinstance(text, str) or not text.strip():
                        raise ValueError()
                except Exception:
                    raise WikiError("Original has no readable text or conversion failed; use another source or ask the operator to check the document", "conversion_failed") from None
                conversion_ms = _elapsed_ms(start)
                self._remember_read(key, text)
            if offset > len(text):
                raise WikiError("Offset outside document; use next_offset from the preceding page", "invalid_argument")
            end = min(len(text), offset + limit)
            return {"kb_revision": self.revision, "source": source, "source_sha256": self._hash(source),
                    "text": text[offset:end], "offset": offset, "total_chars": len(text),
                    "next_offset": end if end < len(text) else None,
                    "representation": "original_markdown" if source.lower().endswith(".md")
                    else "extracted_markdown",
                    "limitation": "Converted text may omit images, scans or layout details.",
                    "timing_ms": {"verify_original_ms": verification_ms,
                                  "conversion_ms": conversion_ms, "cache_hit": cached}}

    def search(self, query, top_k=None):
        """Search the existing MINT hybrid index; verify returned sources against originals."""
        cap = min(_MAX_QUERY_CHARS, self.cfg.max_query_chars, self.cfg.cascade_split_chars)
        if not isinstance(query, str) or not query.strip() or len(query) > cap:
            raise WikiError(f"query must be non-empty and at most {cap} characters", "invalid_argument")
        requested = self.top_k if top_k is None else top_k
        if type(requested) is not int or requested < 1:
            raise WikiError("top_k must be a positive integer; omit it to use the configured limit", "invalid_argument")
        count = min(requested, self.top_k)
        with self._guard():
            hashes = {n: self._hash(n) for n in self.allowed if self._hash(n)}
            start = perf_counter()
            snap = load_kb_snapshot(self.cfg)
            snapshot_ms = _elapsed_ms(start)
            result = {"kb_revision": self.revision, "items": [], "diagnostics": {},
                      "unverified_documents": len(self.allowed) - len(hashes), "requested_top_k": requested,
                      "effective_top_k": count, "max_top_k": self.top_k,
                      "warnings": ([{"code": "top_k_capped",
                                     "message": f"Requested top_k={requested}; using operator limit {self.top_k}"}]
                                   if requested > count else []) + self._hash_warnings(),
                      "timing_ms": {"snapshot_ms": snapshot_ms},
                      "omitted_groups": 0, "unavailable_sources": []}
            if not hashes or snap is None or not snap.index.ntotal:
                result["status"] = "no_searchable_index"
                result["message"] = "No searchable verified index; ask the operator to check the index and source hashes"
                return result
            if any((snap.documents or {}).get(n) != self.documents[n] for n in hashes):
                raise WikiError("Indexed manifest and selected revision differ; restart the MCP server", "kb_changed")
            diag = {}
            start = perf_counter()
            items, _ = search_parent_child(query, self.cfg, k_neighbors=count,
                use_multi_query=False, return_items=True, allow_sources=set(hashes),
                expected_hashes=hashes, snapshot=snap, quiet=True, read_only=True, diagnostics=diag)
            result["timing_ms"]["retrieval_ms"] = _elapsed_ms(start)
            result["diagnostics"] = diag
            if not isinstance(items, list):
                result["status"] = "no_matches" if diag.get("low_conf") else "search_unavailable"
                result["message"] = ("No reliable matches; try a different query or read a known document"
                                     if diag.get("low_conf") else
                                     "Search unavailable; retry or ask the operator to check the search services")
                return result
            verification_ms = 0.0
            verified = {}
            for rank, item in enumerate(items, 1):
                name, ids = item["source"], item["ids"]
                if (name not in hashes or not ids or any(
                        snap.parent_store.get(pid, {}).get("source") != name for pid in ids)):
                    raise WikiError("Search returned a fragment outside its source scope; ask the operator to check the index", "scope_violation")
                if name not in verified:
                    start = perf_counter()
                    try:
                        verified[name] = self._original(name)
                    except WikiError:
                        verified[name] = None
                        result["unavailable_sources"].append(name)
                    finally:
                        verification_ms += _elapsed_ms(start)
                if verified[name] is None:
                    result["omitted_groups"] += 1
                    continue
                row = {"rank": rank, "source": name, "source_sha256": verified[name], "parent_ids": ids,
                       "section": item["path"], "label": item["label"],
                       "indexed_context": item["block"]}
                if _size(result["items"] + [row]) > _MAX_RESULT_BYTES - 8192:
                    result["omitted_groups"] += 1
                    continue
                result["items"].append(row)
            result["timing_ms"]["verify_original_ms"] = round(verification_ms, 3)
            result["status"] = ("partial" if result["omitted_groups"] else
                                "ok" if result["items"] else "no_matches")
            return result



    def graph_lookup(self, signature, *, query=None, node_id=None):
        """Operator-selected snapshot only. Recheck scope, original bytes and evidence per call."""
        from .draft_full_context import prepare_graph_sources
        from .project_graph import graph_neighbors
        from .project_graph_store import MAX_GRAPH_BYTES, validate_project_graph

        if not re.fullmatch("[0-9a-f]{64}", signature):
            raise WikiError("Invalid graph signature", "invalid_argument")
        with self._guard():
            try:
                folder = self.cfg.kb_path / ".mint_project_graphs"
                path = folder / (signature + ".json")
                if folder.is_symlink() or path.is_symlink() or not path.is_file():
                    raise ValueError()
                with path.open("rb") as stream:
                    data = stream.read(MAX_GRAPH_BYTES + 1)
                if len(data) > MAX_GRAPH_BYTES:
                    raise ValueError()
                raw = json.loads(data)
                hashes = raw["source_hashes"]
                if not isinstance(hashes, dict) or not hashes or raw["signature"] != signature:
                    raise ValueError()
                for source, digest in hashes.items():
                    if source not in self._allowed_set or digest != self._hash(source):
                        raise ValueError()
                    self._original(source)
                prepared = prepare_graph_sources(self.cfg, list(hashes))
                graph = validate_project_graph(self.cfg, prepared, raw["roles"], raw)
            except Exception:
                raise WikiError("Check saved graph, scope and source revisions", "graph_unavailable") from None
            if node_id is not None:
                try:
                    nodes, edges = graph_neighbors(graph, node_id)
                except ValueError:
                    raise WikiError("Select a node from graph_search", "invalid_argument") from None
            else:
                term = (query or "").strip().casefold()
                nodes = [n for n in graph["nodes"] if term in n["name"].casefold()]
                edges = []
            return {"status": "ok" if nodes else "no_matches", "graph_signature": signature,
                    "kb_revision": self.revision, "requires_expert_review": True,
                    "source_hashes": hashes, "nodes": nodes, "edges": edges}


def create_wiki_server(access, *, graph_signature=None):
    """Create the server lazily; normal MINT imports do not require the SDK."""
    try:
        from mcp.server import MCPServer
    except ImportError:
        raise WikiError("Install the optional SDK using requirements-mcp.txt") from None
    server = MCPServer("MINT Wiki")

    def safe_call(name, operation, *args):
        observation = wiki_metrics.begin()
        start = perf_counter()
        try:
            result = operation(*args)
        except WikiError as exc:
            # SDK/hosts may replace exception text with a generic tool error.
            # Return a portable, explicit logical error without raw tracebacks.
            result = {"status": "error", "error": {"code": exc.code, "message": str(exc)}}
        except Exception:
            result = {"status": "error", "error": {"code": "internal_error",
                    "message": "MINT tool failed; ask the operator to check the trusted local installation"}}
        result.setdefault("timing_ms", {})["total_ms"] = _elapsed_ms(start)
        if observation is not None:
            observation.finish(name, result)
        return result

    @server.tool()
    def list_documents(offset: int = 0, limit: int = 50) -> dict:
        """Return documents[] (source, source_sha256, format), total, kb_revision, next_offset. Use exact source names. Page limit 1–100, continue from next_offset until null. Check status=error for an error code and message."""
        return safe_call("list_documents", access.list_documents, offset, limit)

    @server.tool()
    def read_document(source: str, offset: int = 0, limit: int = _MAX_READ_CHARS) -> dict:
        """Use exact source from documents[]. Returns text, source, source_sha256, kb_revision, representation, offset, total_chars and next_offset. Character limit per page 1–20000. Continue at next_offset until null. Check status=error for an error code and message."""
        return safe_call("read_document", access.read_document, source, offset, limit)

    def search(query: str, top_k: int | None = None) -> dict:
        return safe_call("search", access.search, query, top_k)

    search.__doc__ = (
        "Find relevant Wiki passages using MINT. Read items[] (rank, source, source_sha256, section, "
        "indexed_context, label, parent_ids). Passage text is items[i].indexed_context. "
        "There is no results field. Missing items is not an empty search. Check status and diagnostics. "
        "no_matches differs from search_unavailable or no_searchable_index. Verify with read_document. "
        f"Omit top_k for the operator default ({access.top_k}); larger requests are capped at {access.top_k}. "
        "Check status, effective_top_k and warnings; status=error includes an actionable error code and message."
    )
    server.tool()(search)

    if graph_signature:
        @server.tool()
        def graph_search(query: str) -> dict:
            """Find proposed systems by name in the operator-selected graph. Empty query lists nodes. Verify evidence."""
            return safe_call("graph_search", lambda: access.graph_lookup(graph_signature, query=query))

        @server.tool()
        def graph_links(node_id: str) -> dict:
            """Get one-hop proposed links and source quotations by graph_search node ID. Verify direction and meaning."""
            return safe_call("graph_links", lambda: access.graph_lookup(graph_signature, node_id=node_id))

    return server


def _main():
    parser = argparse.ArgumentParser(description="Optional read-only MINT Wiki MCP server (stdio)")
    parser.add_argument("--kb-dir", required=True, type=Path, help="Absolute path to an existing trusted KB")
    parser.add_argument("--source", action="append", help="Optional permitted manifest filename; repeat to narrow scope")
    parser.add_argument("--top-k", type=int, default=4, help="Maximum requested search groups (1–12)")
    parser.add_argument("--graph-signature", help="Opt in to a saved project's read-only graph by signature")
    args = parser.parse_args()
    # stdout is reserved for MCP messages; avoid accidental input/secret logs.
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(sys.stderr):
            if not args.kb_dir.is_absolute() or not args.kb_dir.is_dir():
                raise WikiError("Select an existing absolute MINT knowledge base")
            # Do not consume the calling OpenCode project's .env.
            os.chdir(APP_DIR)
            base, _notes = load_settings()
            base = replace(base, kb_dir=str(args.kb_dir.resolve()))
            set_profile(base.profile)
            apply_tls_policy(base)
            info = detect_server_info(base)
            if not base.llm_model and info.get("llm_models"):
                base = replace(base, llm_model=info["llm_models"][0])
            cfg, _ = resolve_settings(base, resolve_model_limits(base, info, None, {}), {})
            access = WikiAccess(cfg, sources=args.source, top_k=args.top_k)
            if args.graph_signature is not None and not re.fullmatch("[0-9a-f]{64}", args.graph_signature):
                raise WikiError("Invalid graph signature")
            server = create_wiki_server(access, graph_signature=args.graph_signature)
        server.run()
    except WikiError as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit("MINT Wiki MCP startup failed; check the local installation")


if __name__ == "__main__":
    _main()
