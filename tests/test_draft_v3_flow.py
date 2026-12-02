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
                raise AssertionError("Global catalogue must not be merged a second time")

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
        assert calls.count("v3_function_discovery") == 1
        assert "v3_function_merge" not in calls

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


def test_global_and_recovery():
    rows = {f"R{i}": {"id": f"R{i}", "source": "a", "section": "Section", "source_role": "need",
                      "quote": "Need.", "text": "Need " + str(i) + " " + "detail " * 12,
                      "kind": "functional", "actor_hint": "", "topics": [],
                      "block_status": "analyzed", "evidence": []}
            for i in range(272)}
    cfg = SimpleNamespace(max_tokens=3000, llm_context_tokens=100000)
    budget = functions.catalogue_budget(cfg)
    trace = []

    def model(_cfg, stage, payload):
        assert stage == "v3_function_discovery"
        assert len(payload["items"]) == 272
        assert functions._size(payload) <= budget
        return {"functions": [{"name": "Function", "description": "Need", "refs": ["R0", "R271"]}]}

    with patch.object(functions, "_json", side_effect=model) as call:
        catalogue, proposals, _, status = functions._functions(cfg, rows, {"target": "X"},
                                                                lambda *_: None, budget, trace)
    assert call.call_count == 1 and status == "merged" and len(catalogue) == 1
    assert catalogue["C1"]["refs"] == ["R0", "R271"]

    # Full response failure, two successful smaller batches, failed merge:
    # all valid local proposals survive, with explicit provisional status.
    def fallback(_cfg, stage, payload):
        if stage == "v3_function_discovery":
            if len(payload["items"]) == 272:
                raise DraftError("Scripted model error")
            return {"functions": [{"name": "Function", "description": "Need",
                                   "refs": [payload["items"][0]["id"]]}]}
        assert stage == "v3_function_merge"
        return {"functions": []}

    trace = []
    with patch.object(functions, "_json", side_effect=fallback):
        catalogue, proposals, statuses, status = functions._functions(cfg, rows, {"target": "X"},
                                                                       lambda *_: None, budget, trace)
    assert status == "provisional" and len(catalogue) == len(proposals) == 2
    assert set(ref for f in catalogue.values() for ref in f["refs"]) == {"R0", "R136"}
    assert any(t["status"] == "model_error" for t in trace)
    assert any(t["rejections"].get("missing_members") for t in trace)
    assert statuses == ["received", "received"]

    # Unknown IDs cannot become evidence, but surviving candidates are visible.
    def partial(_cfg, stage, payload):
        return {"functions": [{"name": "Valid", "description": "Need", "refs": ["R0"]},
                              {"name": "Invalid", "description": "Need", "refs": ["R9999"]}]}

    with patch.object(functions, "_json", side_effect=partial):
        catalogue, _, statuses, status = functions._functions(cfg, rows, {"target": "X"},
                                                               lambda *_: None, budget)
    assert status == "provisional" and statuses == ["partial"]
    assert len(catalogue) == 1 and catalogue["C1"]["refs"] == ["R0"]


def test_restore_and_context():
    from mint import draft_semantic as semantic
    with TemporaryDirectory() as tmp:
        cfg = SimpleNamespace(kb_path=Path(tmp) / "kb", max_tokens=3000, llm_context_tokens=100000)
        path = source_path(cfg, "need.md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("The controller shall collect sensor readings.", encoding="utf-8")
        prepared = prepare_atomic_sources(cfg, ["need.md"])
        def primary(_cfg, stage, payload):
            return {"items": [{"id": b["id"], "status": "analyzed",
                               "provisions": [{"kind": "functional", "text": b["text"],
                                               "refs": [b["id"]], "actor": "", "topics": []}]}
                              for b in payload["blocks"]]}
        with patch.object(semantic, "_json", side_effect=primary):
            snapshot = semantic.analyze_source_blocks(cfg, prepared)
        with patch.object(semantic, "_json", side_effect=AssertionError("must not call model")):
            restored = semantic.restore_semantic(cfg, prepared, snapshot)
        assert restored["restored"] and restored["blocks"] == snapshot["blocks"]
        assert not semantic.semantic_diagnostics(restored)["cold_run"]
        roles = {"need.md": "need"}
        def context_model(_cfg, stage, payload):
            assert stage == "v3_context" and payload["items"]
            return {"target": "Controller", "objective": "Collect readings"}
        with patch.object(functions, "_json", side_effect=context_model):
            proposal = functions.infer_v3_context(cfg, restored, roles, current={"target": "Confirmed"})
        assert proposal["target"] == "Confirmed" and proposal["objective"] == "Collect readings"
        tampered = deepcopy(snapshot)
        tampered["blocks"][0]["quote"] = "Changed"
        try:
            semantic.restore_semantic(cfg, prepared, tampered)
        except ValueError:
            pass
        else:
            raise AssertionError("Changed source quote accepted")
        path.write_text("Changed source", encoding="utf-8")
        try:
            semantic.restore_semantic(cfg, prepared, snapshot)
        except DraftError:
            pass
        else:
            raise AssertionError("Stale registry accepted")


if __name__ == "__main__":
    scenario("Reservation Desk", "Locker Inventory", "Send confirmation to visitors.",
             "Do not disclose visitor names.", "Reply within 30 seconds.",
             "Visitor records contain personal data.", "Notifications use the documented channel.")
    scenario("Equipment Controller", "Maintenance Office", "Track equipment availability.",
             "Do not start an unavailable device.", "Refresh availability within 10 seconds.",
             "Telemetry is operational information.", "Device state is read through the approved interface.")
    test_global_and_recovery()
    test_restore_and_context()
    print("V3 section flow regressions passed")
