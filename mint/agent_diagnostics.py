"""Normalized agent observations. Independent of the transport and UI."""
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


@dataclass(frozen=True)
class DiagnosticSummary:
    events: int
    tools: int
    unknown_events: int
    unresolved_results: int
    observed_errors: int


def summarize(counts, observations):
    """Counts are transport-reported; zero observed errors does not prove success."""
    return DiagnosticSummary(*counts,
                             sum(o.evidence.endswith("_unknown") for o in observations),
                             sum(o.state == "error" or o.result_status == "error" for o in observations))
