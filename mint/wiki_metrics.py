"""Optional local Wiki MCP measurement, independent of agent output.

Unix-only controlled interval, same installation and OS user. No session
attribution: concurrent MCP calls in this installation can be included.
All measurements and opaque document identities stay in memory.
"""
from collections import Counter
from hashlib import sha256
import hmac
import json
import math
import os
from pathlib import Path
import secrets
import socket
import socketserver
import stat
from threading import Lock, Thread

try:
    import fcntl
except ImportError:
    fcntl = None

_OPERATIONS = ("list_documents", "read_document", "search")
_TIMINGS = ("total_ms", "verify_original_ms", "conversion_ms", "snapshot_ms", "retrieval_ms")
_ERRORS = ("wiki_error", "source_unavailable", "source_changed", "source_too_large",
           "conversion_failed", "invalid_source", "invalid_argument", "kb_changed",
           "scope_violation", "internal_error")
# Bound only the diagnostic IPC message and connection setup, never tool output
# or the duration of a tool operation.
_PACKET = 4096
_IO_TIMEOUT = 0.25


def _directory():
    if fcntl is None or not hasattr(socket, "AF_UNIX"):
        raise OSError("unsupported")
    install = Path(__file__).resolve().parent.parent
    key = sha256(os.fsencode(install)).hexdigest()[:24]
    return Path("/tmp") / f"mint-wiki-{os.getuid()}-{key}"


def _private_directory(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("unsafe directory")


def _number(value):
    try:
        return type(value) in (float, int) and value >= 0 and math.isfinite(value)
    except OverflowError:
        return False


def _payload(operation, result, key):
    """Create the only message allowed to leave the MCP handler."""
    timing = result.get("timing_ms", {})
    error = result.get("error", {})
    code = error.get("code") if isinstance(error, dict) else None
    status = result.get("status")
    if status is None and operation in ("list_documents", "read_document"):
        status = "ok"  # These successful tool envelopes have no status field.
    row = {"operation": operation, "status": status if status in
           ("ok", "partial", "no_matches", "error", "search_unavailable", "no_searchable_index")
           else "unknown",
           "error": code if code in _ERRORS else "unknown",
           "timing": {k: timing[k] for k in _TIMINGS if _number(timing.get(k))},
           "cache": timing.get("cache_hit") if type(timing.get("cache_hit")) is bool else None}
    if operation == "read_document" and status != "error":
        source, revision, digest = (result.get(k) for k in ("source", "kb_revision", "source_sha256"))
        offset, total, content = (result.get(k) for k in ("offset", "total_chars", "text"))
        if (all(isinstance(x, str) and x for x in (source, revision, digest))
                and type(offset) is int and type(total) is int and isinstance(content, str)
                and 0 <= offset <= offset + len(content) <= total
                and "next_offset" in result
                and result["next_offset"] == (offset + len(content) if offset + len(content) < total else None)):
            # Per-interval keyed identity for merging page ranges across processes.
            # No original name, revision or source hash leaves this process.
            identity = hmac.new(key, json.dumps([revision, source, digest]).encode(), sha256).hexdigest()
            row["page"] = [identity, offset, offset + len(content), total]
    return row


class Observation:
    def __init__(self, connection, key):
        self.connection = connection
        self.key = key

    def finish(self, operation, result):
        try:
            packet = json.dumps(_payload(operation, result, self.key), allow_nan=False).encode() + b"\n"
            self.connection.sendall(packet)
            self.connection.recv(1)  # Wait for acceptance before returning the tool result.
        except Exception:
            pass  # Optional instrumentation must never fail the operation.
        finally:
            self.connection.close()


def begin():
    """Try to join the active interval before invoking a Wiki tool."""
    connection = None
    try:
        directory = _directory()
        _private_directory(directory)
        endpoint = directory / "metrics.sock"
        if not stat.S_ISSOCK(endpoint.lstat().st_mode):
            return None
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.settimeout(_IO_TIMEOUT)
        connection.connect(str(endpoint))
        with connection.makefile("rb") as reader:
            key = reader.readline(65).strip()
        if len(key) != 64 or any(c not in b"0123456789abcdef" for c in key):
            raise ValueError("invalid handshake")
        return Observation(connection, bytes.fromhex(key.decode()))
    except Exception:
        if connection is not None:
            connection.close()
        return None


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        collector = self.server.collector
        if not collector.admit(self.request):
            return
        try:
            self.wfile.write(collector.key.hex().encode() + b"\n")
            line = self.rfile.readline(_PACKET + 1)
            if len(line) > _PACKET or not line.endswith(b"\n"):
                return
            collector.record(json.loads(line))
            self.wfile.write(b"1")
        except (OSError, ValueError, TypeError, RecursionError):
            pass
        finally:
            collector.release(self.request)


# Defined conditionally so importing MINT on Windows remains supported.
if hasattr(socketserver, "ThreadingUnixStreamServer"):
    class _Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True
        block_on_close = False
else:
    _Server = None


def _new_group():
    return {"calls": 0, "statuses": Counter(), "error_codes": Counter(),
            "timing": {k: {"reported": 0, "sum_ms": None} for k in _TIMINGS},
            "cache": {"hits": 0, "misses": 0, "not_reported": 0}}


class Interval:
    """One exclusive, explicitly requested measurement interval per installation."""
    def __init__(self):
        self.key = secrets.token_bytes(32)
        self.lock = Lock()
        self.closed = False
        self.connections = set()
        self.started = 0
        self.completed = 0
        self.groups = {op: _new_group() for op in _OPERATIONS}
        self.pages = {}
        self.unknown_pages = 0
        self._lease = None
        self._server = None
        self._thread = None

    def start(self):
        try:
            directory = _directory()
            directory.mkdir(mode=0o700, exist_ok=True)
            _private_directory(directory)
            self._lease = open(directory / "lease", "a+b")
            fcntl.flock(self._lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except Exception:
            if self._lease is not None:
                self._lease.close()
                self._lease = None
            return False
        try:
            endpoint = directory / "metrics.sock"
            endpoint.unlink(missing_ok=True)  # Only under our exclusive lease.
            self._server = _Server(str(endpoint), _Handler)
            self._server.collector = self
            endpoint.chmod(0o600)
            self._thread = Thread(target=self._server.serve_forever,
                                  kwargs={"poll_interval": 0.05}, daemon=True)
            self._thread.start()
            return True
        except Exception:
            try:
                self._cleanup()
            except OSError:
                pass
            return False

    def admit(self, connection):
        with self.lock:
            if self.closed:
                return False
            self.started += 1
            self.connections.add(connection)
            return True

    def release(self, connection):
        with self.lock:
            self.connections.discard(connection)

    def record(self, row):
        if not isinstance(row, dict) or row.get("operation") not in _OPERATIONS:
            return
        timing = row.get("timing")
        if not isinstance(timing, dict):
            return
        with self.lock:
            if self.closed:
                return
            operation = row["operation"]
            group = self.groups[operation]
            status = row.get("status")
            status = status if status in ("ok", "partial", "no_matches", "error",
                                          "search_unavailable", "no_searchable_index") else "unknown"
            group["calls"] += 1
            self.completed += 1
            group["statuses"][status] += 1
            if status == "error":
                code = row.get("error")
                group["error_codes"][code if code in _ERRORS else "unknown"] += 1
            for name, item in group["timing"].items():
                value = timing.get(name)
                if _number(value):
                    total = value if not item["reported"] else (
                        item["sum_ms"] + value if item["sum_ms"] is not None else None)
                    item["reported"] += 1
                    item["sum_ms"] = total if _number(total) else None
            cache = row.get("cache")
            group["cache"]["hits" if cache is True else "misses" if cache is False else "not_reported"] += 1
            if operation == "read_document" and status != "error":
                self._page(row.get("page"))

    def _page(self, page):
        if (not isinstance(page, list) or len(page) != 4
                or not isinstance(page[0], str) or len(page[0]) != 64
                or any(c not in "0123456789abcdef" for c in page[0])
                or any(type(x) is not int for x in page[1:])
                or not 0 <= page[1] <= page[2] <= page[3]):
            self.unknown_pages += 1
            return
        identity, start, end, total = page
        totals, ranges = self.pages.setdefault(identity, (set(), []))
        totals.add(total)
        ranges.append((start, end))
        merged = []
        for left, right in sorted(ranges):
            if merged and left <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], right))
            else:
                merged.append((left, right))
        ranges[:] = merged

    def _cleanup(self):
        try:
            if self._server is not None:
                endpoint = Path(self._server.server_address)
                self._server.server_close()
                endpoint.unlink(missing_ok=True)
        finally:
            if self._lease is not None:
                self._lease.close()
                self._lease = None

    def finish(self):
        with self.lock:
            self.closed = True
            for connection in self.connections:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            full = sum(len(totals) == 1 and ranges == [(0, next(iter(totals)))]
                       for totals, ranges in self.pages.values())
            result = {"status": "collected" if self.completed else "no_observations",
                      "scope": "same_installation_controlled_interval",
                      "attributed_to_agent_request": False,
                      "started": self.started, "completed": self.completed,
                      "unfinished_or_unrecorded": self.started - self.completed,
                      "by_operation": self.groups,
                      "distinct_documents_with_pages": len(self.pages),
                      "distinct_documents_fully_returned": full,
                      "reads_without_page_evidence": self.unknown_pages}
            self.pages.clear()
            self.key = b""
        try:
            self._server.shutdown()
        finally:
            self._cleanup()
        return result
