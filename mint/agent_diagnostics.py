"""Normalized agent observations. Independent of the transport and UI."""
from collections import Counter
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class WikiSource:
    name: str
    sha256: str = ""


@dataclass(frozen=True)
class ToolObservation:
    tool: str
    state: str
    operation: str
    servers: tuple[str, ...]
    revision: str
    result_status: str
    sources: tuple[WikiSource, ...]
    matching_paths: tuple[str, ...]
    evidence: str = "direct"
    output_kind: str = ""
    output_schema: tuple[str, ...] = ()
    error_code: str = ""
    low_conf: bool | None = None
    full_document: bool = False
    empty_search: bool = False
    timing_ms: tuple[tuple[str, float], ...] = ()
    cache_hit: bool | None = None


@dataclass(frozen=True)
class DiagnosticSummary:
    events: int
    tools: int
    unknown_events: int
    unresolved_results: int
    observed_errors: int
    reported_calls: tuple[tuple[str, int], ...] = ()
    reported_failures: int = 0
    result_groups: tuple[tuple[str, int, int], ...] = ()
    low_conf_searches: int = 0
    complete_documents: int = 0
    incomplete_metadata: int = 0
    incomplete_results: int = 0
    search_confidence_reported: int = 0
    server_calls: tuple[tuple[str, int, int], ...] = ()
    truncated_outputs: int = 0
    rejected: int = 0
    projected_reads: int = 0
    empty_searches: int = 0
    unverified_search_batches: int = 0


def _results(observations):
    return [o for o in observations if o.evidence in ("execute_result", "execute_error")
            or (o.evidence == "direct" and (o.revision or o.result_status or o.state == "error"))]


def summarize(counts, observations):
    """Counts are transport-reported; zero observed errors does not prove success."""
    calls = [o for o in observations if o.evidence == "execute_call"]
    results = _results(observations)
    def error(o):
        return o.state == "error" or o.result_status == "error"
    groups = Counter(o.operation for o in results)
    failures = Counter(o.operation for o in results if error(o))
    evidence = Counter(o.evidence for o in observations)
    servers = Counter(c.tool.rsplit(".", 1)[0] for c in calls if "." in c.tool)
    server_errors = Counter(c.tool.rsplit(".", 1)[0] for c in calls if "." in c.tool and error(c))
    return DiagnosticSummary(
        *counts, sum(o.evidence.endswith("_unknown") for o in observations),
        sum(error(o) for o in results),
        tuple(sorted(Counter(o.tool for o in calls).items())),
        sum(error(o) for o in calls),
        tuple((op, n, failures[op]) for op, n in sorted(groups.items())),
        sum(o.operation == "search" and o.low_conf is True for o in results),
        len({(o.revision, src.name, src.sha256) for o in results
             if o.full_document for src in o.sources if src.sha256}),
        sum(o.evidence == "execute_metadata_incomplete" for o in observations),
        sum(o.evidence == "execute_incomplete_result" for o in observations),
        sum(o.operation == "search" and o.low_conf is not None for o in results),
        server_calls=tuple((s, n, server_errors[s]) for s, n in sorted(servers.items())),
        truncated_outputs=evidence["execute_truncated"],
        rejected=evidence["execute_rejected"],
        projected_reads=evidence["execute_projected_read"],
        empty_searches=sum(o.empty_search for o in results),
        unverified_search_batches=evidence["execute_unverified_search"])

# Export is an allowlist, not redaction of arbitrary agent-controlled text.
_OPERATIONS = ("list_documents", "search", "read_document")
_TIMINGS = ("total_ms", "verify_original_ms", "conversion_ms", "snapshot_ms", "retrieval_ms")
_RESULT_ERRORS = ("invalid_argument", "invalid_source", "source_unavailable",
                  "source_too_large", "source_changed", "conversion_failed",
                  "kb_changed", "scope_violation")


def _nonnegative(value):
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def _bucket(value, allowed):
    return value if isinstance(value, str) and value in allowed else "unknown"


def _timings(results):
    output = {}
    for key in _TIMINGS:
        values = []
        for row in results:
            value = dict(row.timing_ms).get(key)
            if _nonnegative(value):
                values.append(value)
        try:
            total = math.fsum(values)
        except OverflowError:
            total = None  # Valid individual values can overflow when aggregated.
        output[key] = {"reported": len(values), "sum_ms": total if values and _nonnegative(total) else None}
    return output


def diagnostic_report(counts, observations):
    """Content-free counts of recognized evidence. Timings may overlap."""
    summary = summarize(counts, observations)
    results = _results(observations)
    groups = {}
    calls = [o for o in observations if o.evidence == "execute_call"]
    reported_by_operation = {}
    for operation in (*_OPERATIONS, "unknown"):
        rows = [o for o in calls if _bucket(o.operation, _OPERATIONS) == operation]
        reported_by_operation[operation] = {
            "count": len(rows),
            "configured_wiki_prefix": sum(bool(o.servers) for o in rows),
            "error": sum(o.state == "error" for o in rows),
        }
    for operation in (*_OPERATIONS, "unknown"):
        rows = [o for o in results if _bucket(o.operation, _OPERATIONS) == operation]
        hits = sum(o.cache_hit is True for o in rows)
        misses = sum(o.cache_hit is False for o in rows)
        groups[operation] = {
            "results": len(rows),
            "errors": sum(o.state == "error" or o.result_status == "error" for o in rows),
            "timing": _timings(rows),
            "cache": {"hits": hits, "misses": misses, "not_reported": len(rows) - hits - misses},
        }
    return {
        "independently_traced": False,
        "transport": {"events": summary.events, "tool_events": summary.tools,
                      "unknown_events": summary.unknown_events},
        "reported_calls": {"count": sum(n for _, n in summary.reported_calls),
                           "errors": summary.reported_failures,
                           "incomplete_metadata": summary.incomplete_metadata,
                           "by_operation": reported_by_operation},
        "recognized_results": {
            "count": len(results), "errors": summary.observed_errors,
            "by_operation": groups,
            "error_codes": dict(Counter(_bucket(o.error_code, _RESULT_ERRORS)
                                        for o in results if o.state == "error" or o.result_status == "error")),
            "unresolved": summary.unresolved_results, "incomplete": summary.incomplete_results,
            "truncated": summary.truncated_outputs, "rejected": summary.rejected,
            "projected_reads": summary.projected_reads,
            "unverified_search_batches": summary.unverified_search_batches,
            "empty_searches": summary.empty_searches,
            "low_confidence_searches": summary.low_conf_searches,
            "search_confidence_reported": summary.search_confidence_reported,
            "distinct_complete_documents": summary.complete_documents,
        },
        "snapshot_evidence": {
            "distinct_reported_revisions": len({o.revision for o in observations if o.revision}),
            "results_with_revision": sum(bool(o.revision) for o in results),
            "results_with_local_match": sum(bool(o.matching_paths) for o in results),
            "distinct_matching_local_paths": len({p for o in observations for p in o.matching_paths}),
        },
    }


def verification_report(verification):
    """Only aggregate local verification statuses, never names or quotations."""
    states = [state == "verified" for _, state in verification.sources]
    states.extend(state == "match" for _, _, state in verification.quotes)
    evidence = ("none_confirmed" if not any(states) else
                "all_detected_confirmed" if all(states) else "partially_confirmed")
    return {
        "evidence": evidence,
        "status": _bucket(verification.status, ("checked", "unconfirmed", "changed", "cancelled", "unavailable")),
        "sources": dict(Counter(_bucket(state, ("not_indexed", "not_observed", "unavailable", "verified"))
                                for _, state in verification.sources)),
        "quotes": dict(Counter(_bucket(state, ("match", "not_matched", "unchecked", "partial",
                                                     "insufficient", "unknown_source", "revision_mismatch"))
                               for _, _, state in verification.quotes)),
        "semantic_correctness_checked": False,
    }
