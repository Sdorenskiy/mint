"""Read-only graph extraction lab. All LLM traffic goes through MINT's gateway.
No optional library is imported by ordinary graph or drafting paths.
"""
import asyncio
import json
import math
import re
import time
from importlib.metadata import version, PackageNotFoundError

from .draft_target_analysis import _verify_originals
from .project_graph import build_project_graph, graph_signature
from .prompts import render
from .services import ask_llm, TRUNCATED_MARKERS

METHODS = ("A", "B", "C", "D")
PACKAGES = {"C": "neo4j-graphrag", "D": "langextract"}


def dependency_version(method):
    if method not in PACKAGES:
        return "builtin"
    try:
        return version(PACKAGES[method])
    except PackageNotFoundError:
        return None


class ExperimentError(ValueError):
    pass


def _numbered(text):
    return "\n".join(f"L{i}: {line}" for i, line in enumerate(text.split("\n"), 1))


class Gateway:
    def __init__(self, cfg, tokens, diag):
        self.cfg, self.tokens, self.diag = cfg, tokens, diag

    def __call__(self, prompt):
        system = render("graph_lab_system")
        ratio = float(self.cfg.chars_per_token or 2.5)
        estimate = max(len((system + prompt).encode("utf-8")),
                       math.ceil((len(system) + len(prompt)) / ratio)) + 1024
        self.diag["input_tokens_estimate"] = max(self.diag.get("input_tokens_estimate", 0), estimate)
        if not self.cfg.llm_context_known or self.cfg.llm_context_tokens <= 0:
            raise ExperimentError("context_unknown")
        if estimate + self.tokens > self.cfg.llm_context_tokens:
            raise ExperimentError("context_budget")
        if self.diag["application_calls"] >= 12:
            raise ExperimentError("call_limit")
        self.diag["application_calls"] += 1
        answer = ask_llm(system, prompt, self.cfg, temperature=0, max_tokens=self.tokens)
        if not isinstance(answer, str) or not answer.strip() or answer.lstrip().startswith("❌"):
            raise ExperimentError("model_error")
        self.diag["response_chars"] += len(answer)
        if any(marker in answer for marker in TRUNCATED_MARKERS):
            raise ExperimentError("response_truncated")
        return answer


def _direct(text, gateway):
    answer = gateway(render("graph_lab_direct") + "\n\n" + _numbered(text))
    answer = re.sub(r"^\s*\x60{3}(?:json)?\s*|\s*\x60{3}\s*$", "", answer.strip(), flags=re.I)
    return json.loads(answer)


def _neo(text, gateway):
    from neo4j_graphrag.components.entity_relation_extractor import LLMEntityRelationExtractor
    from neo4j_graphrag.components.schema import GraphSchema, NodeType, RelationshipType, PropertyType
    from neo4j_graphrag.components.types import TextChunk
    from neo4j_graphrag.llm import LLMInterface
    from neo4j_graphrag.llm.types import LLMResponse

    class Adapter(LLMInterface):
        def invoke(self, input, *args, **kwargs):
            return LLMResponse(content=gateway(input))

        async def ainvoke(self, input, *args, **kwargs):
            return self.invoke(input, *args, **kwargs)

    def props(names):
        return [PropertyType(name=n, type="STRING") for n in names.split()]

    schema = GraphSchema(node_types=[NodeType(label="System", properties=props(
        "name description aliases phase evidence_lines"))],
        relationship_types=[RelationshipType(label="INTERACTS", properties=props(
            "kind object condition protocol phase evidence_lines"))])
    extractor = LLMEntityRelationExtractor(llm=Adapter(model_name=gateway.cfg.llm_model),
                                           prompt_template=render("graph_lab_neo"),
                                           create_lexical_graph=False)
    result = asyncio.run(extractor.extract_for_chunk(schema, "", TextChunk(text=_numbered(text), index=0)))
    return {"nodes": [{"id": n.id, **(n.properties or {})} for n in result.nodes],
            "edges": [{"source": e.start_node_id, "target": e.end_node_id, **(e.properties or {})}
                      for e in result.relationships]}


def _lang(text, gateway):
    import langextract as lx
    from langextract.core.base_model import BaseLanguageModel
    from langextract.core.types import ScoredOutput

    class Adapter(BaseLanguageModel):
        def infer(self, batch_prompts, **kwargs):
            for prompt in batch_prompts:
                yield [ScoredOutput(score=1.0, output=gateway(prompt))]

    # Examples and extraction instructions are translated together with MINT prompts.
    example = json.loads(render("graph_lab_example"))
    examples = [lx.data.ExampleData(text=example["text"], extractions=[
        lx.data.Extraction(extraction_class=e["class"], extraction_text=e["text"],
                           attributes=e["attributes"]) for e in example["extractions"]])]
    result = lx.extract(text, prompt_description=render("graph_lab_lang"), examples=examples,
                        model=Adapter(), use_schema_constraints=False, fence_output=False,
                        max_char_buffer=max(1000, len(text) + 1), extraction_passes=1,
                        max_workers=1, show_progress=False, fetch_urls=False,
                        resolver_params={"suppress_parse_errors": False})
    nodes, edges = [], []
    for e in result.extractions or []:
        attrs = dict(e.attributes or {})
        span = e.char_interval
        # Do not equate a fuzzy alignment with an exact quote.
        start = getattr(span, "start_pos", None)
        end = getattr(span, "end_pos", None)
        if (type(start) is int and type(end) is int and 0 <= start < end <= len(text)
                and text[start:end] == e.extraction_text):
            attrs["span"] = [start, end]
        if e.extraction_class == "system":
            nodes.append({"id": attrs.get("name"), **attrs})
        elif e.extraction_class == "interaction":
            edges.append(attrs)
        else:
            edges.append({"unrecognized_class": e.extraction_class, **attrs})
    return {"nodes": nodes, "edges": edges}


def _s(value):
    return value.strip() if isinstance(value, str) else ""


def _phase(value):
    return value if value in ("current", "planned", "unknown") else "unknown"


def _key(value):
    return re.sub(r"[\W_]+", "", _s(value).casefold())


def _aliases(value):
    if isinstance(value, str):
        return [x.strip() for x in value.split("|") if x.strip()]
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


def _proof(row, text):
    lines = text.split("\n")
    ids = row.get("evidence_lines", [])
    if isinstance(ids, str):
        ids = [int(x) for x in re.findall(r"\bL?(\d+)\b", ids)]
    if isinstance(ids, list) and ids and all(type(i) is int and 1 <= i <= len(lines) for i in ids):
        return [{"line": i, "quote": lines[i-1]} for i in dict.fromkeys(ids) if lines[i-1].strip()]
    span = row.get("span")
    if (isinstance(span, list) and len(span) == 2 and all(type(i) is int for i in span)
            and 0 <= span[0] < span[1] <= len(text)):
        return [{"start": span[0], "end": span[1], "quote": text[span[0]:span[1]]}]
    return []


def normalize(raw, text):
    """Keep all structurally valid proposals, including unlocated evidence.
    Ambiguous endpoint aliases are never resolved arbitrarily.
    """
    if not isinstance(raw, dict) or any(not isinstance(raw.get(k), list) for k in ("nodes", "edges")):
        raise ExperimentError("invalid_schema")
    if len(raw["nodes"]) > 60 or len(raw["edges"]) > 180:
        raise ExperimentError("graph_limit")
    nodes, edges, rejected, lookup, explicit_ids = [], [], [], {}, set()
    for row in raw["nodes"]:
        if not isinstance(row, dict) or not _s(row.get("name")) or not _s(row.get("id")):
            rejected.append({"code": "invalid_node", "candidate": row})
            continue
        name, rid = _s(row["name"]), _s(row["id"])
        if rid in explicit_ids:
            rejected.append({"code": "duplicate_id", "candidate": row})
            continue
        explicit_ids.add(rid)
        node = {"id": "S" + str(len(nodes)+1), "name": name, "description": _s(row.get("description")),
                "aliases": _aliases(row.get("aliases")), "phase": _phase(row.get("phase")),
                "evidence": _proof(row, text)}
        nodes.append(node)
        for alias in [rid, name, *node["aliases"]]:
            if _key(alias):
                lookup.setdefault(_key(alias), set()).add(node["id"])
    for row in raw["edges"]:
        if not isinstance(row, dict):
            rejected.append({"code": "invalid_edge", "candidate": row})
            continue
        a, b = lookup.get(_key(row.get("source")), set()), lookup.get(_key(row.get("target")), set())
        if len(a) != 1 or len(b) != 1 or a == b or not _s(row.get("kind")):
            rejected.append({"code": "invalid_or_ambiguous_endpoint_or_kind", "candidate": row})
            continue
        edges.append({"id": "E" + str(len(edges)+1), "source": next(iter(a)), "target": next(iter(b)),
                      **{k: _s(row.get(k)) for k in ("kind", "object", "condition", "protocol")},
                      "phase": _phase(row.get("phase")), "evidence": _proof(row, text)})
    return {"nodes": nodes, "edges": edges, "rejected_candidates": rejected,
            "rejected": len(rejected)}


def run_experiment(cfg, prepared, roles, method, tokens):
    if method not in METHODS or len(prepared["markdown"]) != 1 or not 256 <= tokens <= 32768:
        raise ExperimentError("invalid_input")
    _verify_originals(cfg, prepared)
    text = next(iter(prepared["markdown"].values()))
    diag = {"application_calls": 0, "response_chars": 0, "output_tokens_reserved": tokens,
            "source_chars": len(text)}
    started = time.perf_counter()
    result = {"format": "mint-graph-lab/1", "method": method, "model": cfg.llm_model,
              "signature": graph_signature(prepared, roles), "source_hashes": prepared["hashes"],
              "library_version": dependency_version(method), "diagnostics": diag}
    try:
        if method == "A":
            graph = build_project_graph(cfg, prepared, roles, output_tokens=tokens)
            diag.update(graph["diagnostics"])
            result.update(nodes=graph["nodes"], edges=graph["edges"],
                          rejected=sum(graph["rejected"].values()), rejected_candidates=[])
        else:
            if not result["library_version"]:
                raise ExperimentError("dependency_missing")
            gateway = Gateway(cfg, tokens, diag)
            raw = {"B": _direct, "C": _neo, "D": _lang}[method](text, gateway)
            result.update(normalize(raw, text))
        _verify_originals(cfg, prepared)
    except Exception as exc:
        # Never show third-party exception text: it can include source material or credentials.
        code = getattr(exc, "code", None)
        if isinstance(exc, ExperimentError):
            code = str(exc)
        allowed = {"context_unknown", "context_budget", "model_error", "response_truncated",
                   "invalid_json", "invalid_schema", "dependency_missing", "call_limit", "graph_limit",
                   "source_changed", "invalid_input"}
        if isinstance(exc, json.JSONDecodeError):
            code = "invalid_json"
        result.update(error=code if code in allowed else "backend_error",
                      error_type=type(exc).__name__, nodes=[], edges=[], rejected=0, rejected_candidates=[])
    diag["seconds"] = round(time.perf_counter()-started, 3)
    return result
