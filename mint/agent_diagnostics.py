"""Normalized agent observations. Independent of the transport and UI."""
from collections import Counter
from dataclasses import dataclass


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


def summarize(counts, observations):
    """Counts are transport-reported; zero observed errors does not prove success."""
    calls = [o for o in observations if o.evidence == "execute_call"]
    results = [o for o in observations if o.evidence in ("execute_result", "execute_error")
               or (o.evidence == "direct" and (o.revision or o.result_status or o.state == "error"))]
    def error(o):
        return o.state == "error" or o.result_status == "error"
    groups = Counter(o.operation for o in results)
    failures = Counter(o.operation for o in results if error(o))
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
        sum(o.operation == "search" and o.low_conf is not None for o in results))
