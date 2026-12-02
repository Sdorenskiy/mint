"""Two offline V3 section-flow scenarios: scripted LLM, real source and Word bytes."""
from copy import deepcopy
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import draft_v3_functions as functions
from mint import draft_v3_section as section
from mint.draft_atomic import prepare_atomic_sources
from mint.draft_section_pilot import pilot_sections
from mint.draft_semantic import build_source_registry
from mint.kb import source_path
from mint.template_draft import DraftError


def template():
    doc = Document()
    doc.add_paragraph("Unchanged front matter")
    doc.add_heading("Functional obligations", level=1)
    doc.add_paragraph("[Describe the required functions.]")
    doc.add_paragraph("Example: fictional example")
    doc.add_heading("Fixed information", level=1)
    doc.add_paragraph("Unchanged body")
    doc.add_heading("Tables", level=1)
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "Unchanged table"
    stream = io.BytesIO()
    doc.save(stream)
    return stream.getvalue()


def scenario(target, external, duty, prohibition, metric, category, b_text):
    roles = {"needs.md": "need", "architecture.md": "architecture"}
    owner = target + " is responsible for " + duty
    other = external + " performs the external task."
    example = "Example only: use identifier 999."
    misassigned = "An obligation with conflicting actor."
    source_rows = [duty, prohibition, metric, category, example, misassigned]
    with TemporaryDirectory() as tmp:
        cfg = SimpleNamespace(kb_path=Path(tmp) / "kb", max_tokens=3000,
                              llm_context_tokens=100000, max_query_chars=2000)
        for name, text in (("needs.md", "\n\n".join(source_rows)),
                           ("architecture.md", "\n\n".join([owner, other])),
                           ("reference.md", b_text), ("unselected.md", "Should never be used.")):
            path = source_path(cfg, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        prepared = prepare_atomic_sources(cfg, list(roles))
        semantic = build_source_registry(prepared)
        for b in semantic["blocks"]:
            q = b["quote"]
            b["status"] = "analyzed"
            b["provisions"] = [{"id": b["id"] + ".P1", "refs": [b["id"]], "text": q,
                                "kind": "non_requirement" if q == prohibition else
                                        "example" if q == example else "functional",
                                "actor": "", "topics": [], "warnings": []}]
        original = deepcopy(semantic)
        rows = functions.semantic_rows(semantic, roles)
        ids = {r["text"]: rid for rid, r in rows.items()}
        context = {"target": target}
        calls = []

        def model(cfg, stage, payload):
            calls.append(stage)
            if stage == "v3_function_discovery":
                return {"functions": [{"name": "Manage duty", "description": duty,
                                       "refs": [payload["items"][0]["id"]]}]}
            if stage == "v3_function_merge":
                assert len(payload["functions"]) >= 2
                return {"functions": [{"name": "Manage duty", "description": duty,
                                       "members": [h["id"] for h in payload["functions"]]}]}
            assert stage == "v3_allocation"
            results = []
            for item in payload["items"]:
                rid, q = item["id"], item["text"]
                refs = [rid]
                available = {r["id"] for r in payload["items"] + payload["related"]}
                if q == duty:
                    assert ids[owner] in available
                    refs.append(ids[owner])
                category_ = "other" if q == other else "context" if q == example else "target"
                actor = external if q in (other, misassigned) else target
                results.append({"id": rid, "category": category_, "actor": actor,
                                "reason": "Scripted responsibility", "function_ids": ["C1"],
                                "refs": refs})
            return {"items": results}

        with patch.object(functions, "_json", side_effect=model):
            analysis = functions.assemble_functions(cfg, semantic, roles, context)
        assert semantic == original
        assert analysis["merge_status"] == "merged"
        assert len(analysis["functions"]) == 1
        assert set(analysis["decisions"]) == set(rows)
        assert analysis["decisions"][ids[prohibition]]["category"] == "target"
        assert analysis["decisions"][ids[misassigned]]["category"] == "uncertain"
        assert analysis["decisions"][ids[other]]["category"] == "other"
        assert ids[example] not in functions.function_members(analysis, ["C1"])
        assert ids[prohibition] in functions.function_members(analysis, ["C1"])
        assert calls.count("v3_function_discovery") >= 2

        raw = template()
        options = pilot_sections(raw)
        assert len(options) == 1 and options[0]["title"] == "Functional obligations", options
        index = options[0]["index"]
        references = {"reference.md": "normative"}

        def search(query, cfg, **kw):
            assert kw["allow_sources"] == ("reference.md",)
            assert set(kw["exclude_sources"]) == set(roles)
            assert kw["expected_hashes"].keys() == references.keys()
            return [{"source": "reference.md", "path": "Policy", "block": b_text},
                    {"source": "unselected.md", "path": "Other", "block": "Forbidden source."}], []

        def derive(cfg, stage, payload):
            assert stage == "v3_derivation"
            assert all(r["id"] not in (ids[other], ids[example], ids[misassigned]) for r in payload["items"])
            claims, dispositions = [], []
            for item in payload["items"]:
                rid, q = item["id"], item["text"]
                dispositions.append({"id": rid, "status": "proposed"})
                refs = [rid]
                if q == duty:
                    refs.append(ids[owner])
                claims.append({"text": q, "need_refs": [rid], "basis_refs": refs,
                               "reference_refs": []})
                if q == metric:
                    claims.append({"text": "Mandatory 987654 seconds.", "need_refs": [rid],
                                   "basis_refs": refs, "reference_refs": []})
            # Unknown B references cannot create paragraphs.
            rid = payload["items"][0]["id"]
            claims.append({"text": "Invented product.", "need_refs": [rid],
                           "basis_refs": [rid], "reference_refs": ["B99999"]})
            return {"claims": claims, "dispositions": dispositions}

        with patch.object(functions, "_json", side_effect=derive), \
                patch.object(section, "search_parent_child", side_effect=search):
            derived = section.derive_section(cfg, analysis, raw, index, ["C1"],
                                             reference_sources=references, excluded=[ids[category]])
        assert ids[category] not in derived["dispositions"]
        assert derived["excluded"] == [ids[category]]
        assert all(r["source"] == "reference.md" for r in derived["references"].values())
        assert derived["references"], "RAG must actually contribute candidate evidence"
        assert any(c["warnings"] == ["number_not_literal"] for c in derived["claims"])
        assert not any(c["text"] == "Invented product." for c in derived["claims"])
        assert ids[prohibition] in derived["dispositions"]
        accepted = [c["id"] for c in derived["claims"] if not c["warnings"]]
        word, report = section.render_section(cfg, raw, analysis, derived, accepted)
        doc = Document(io.BytesIO(word))
        text = [p.text for p in doc.paragraphs]
        assert prohibition in text and metric in text
        assert "Unchanged front matter" in text and "Unchanged body" in text
        assert doc.tables[0].cell(0, 0).text == "Unchanged table"
        assert not any("fictional example" in t or "987654" in t for t in text)
        assert ids[category] not in report["written_need_ids"]
        assert report["traceability"] and report["requires_expert_review"]
        try:
            section.render_section(cfg, raw, analysis, derived, [c["id"] for c in derived["claims"]])
        except ValueError:
            pass
        else:
            raise AssertionError("A number warning must not be silently written")
        changed = deepcopy(analysis)
        changed["context"]["target"] = external
        try:
            section.render_section(cfg, raw, changed, derived, accepted)
        except ValueError:
            pass
        else:
            raise AssertionError("Stale function review reused")
        source_path(cfg, "needs.md").write_text("Changed original", encoding="utf-8")
        try:
            section.render_section(cfg, raw, analysis, derived, accepted)
        except DraftError:
            pass
        else:
            raise AssertionError("Stale original reused")


def test_incomplete_merge():
    rows = {"R1": {"id": "R1", "source": "a", "section": "", "source_role": "need",
                   "quote": "Need.", "text": "Need.", "kind": "functional", "actor_hint": "",
                   "topics": [], "block_status": "analyzed", "evidence": []}}
    cfg = SimpleNamespace(max_tokens=3000, llm_context_tokens=100000)
    answers = [{"functions": [{"name": "Function", "description": "Need", "refs": ["R1"]}]},
               {"functions": []}]
    with patch.object(functions, "_json", side_effect=answers):
        catalogue, proposals, _, status = functions._functions(cfg, rows, {"target": "X"},
                                                                lambda *_: None, 8000)
    assert catalogue == {} and proposals and status == "invalid_merge"


if __name__ == "__main__":
    scenario("Reservation Desk", "Locker Inventory", "Send confirmation to visitors.",
             "Do not disclose visitor names.", "Reply within 30 seconds.",
             "Visitor records contain personal data.", "Notifications use the documented channel.")
    scenario("Equipment Controller", "Maintenance Office", "Track equipment availability.",
             "Do not start an unavailable device.", "Refresh availability within 10 seconds.",
             "Telemetry is operational information.", "Device state is read through the approved interface.")
    test_incomplete_merge()
    print("V3 section flow regressions passed")
