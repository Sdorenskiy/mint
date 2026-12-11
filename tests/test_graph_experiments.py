"""Synthetic graph lab contract; optional real library adapters with a mocked gateway."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import graph_experiments as lab
from mint.i18n import use_lang

TEXT = "Target design: System Alpha sends packets to Beta.\nBeta returns a receipt to Alpha."
CFG = SimpleNamespace(llm_model="test", chars_per_token=2.5, llm_context_known=True,
                      llm_context_tokens=200000, max_tokens=8000)
RAW = {"nodes": [
    {"id": "S1", "name": "System Alpha", "aliases": ["Alpha"], "phase": "planned", "evidence_lines": [1]},
    {"id": "S2", "name": "System Beta", "aliases": ["Beta"], "phase": "planned", "evidence_lines": [1]}],
    "edges": [
        {"source": "Alpha", "target": "Beta", "kind": "Send packets", "phase": "planned", "evidence_lines": [1]},
        {"source": "Beta", "target": "Alpha", "kind": "Receipt", "phase": "planned", "evidence_lines": [2]},
        {"source": "S1", "target": "S2", "kind": "Other candidate", "evidence_lines": [999]},
        {"source": "S1", "target": "missing", "kind": "Unknown endpoint"}]}
PREPARED = {"hashes": {"synthetic.md": "1"*64}, "revisions": {"synthetic.md": "2"*64},
            "markdown": {"synthetic.md": TEXT}, "template": "", "sections": []}
ROLES = {"synthetic.md": "architecture"}


def base_tests():
    result = lab.normalize(RAW, TEXT)
    assert len(result["nodes"]) == 2 and len(result["edges"]) == 3
    assert result["edges"][1]["source"] == "S2" and result["edges"][1]["target"] == "S1"
    assert result["edges"][1]["evidence"][0]["quote"] == TEXT.splitlines()[1]
    assert result["edges"][2]["evidence"] == [] and result["edges"][2]["phase"] == "unknown"
    assert result["rejected"] == 1 and result["rejected_candidates"][0]["candidate"]["target"] == "missing"
    ambiguous = {"nodes": RAW["nodes"] + [{"id": "S3", "name": "Alpha"}], "edges": [RAW["edges"][0]]}
    assert lab.normalize(ambiguous, TEXT)["rejected"] == 1
    with patch.object(lab, "_verify_originals"), patch.object(lab, "ask_llm", return_value=json.dumps(RAW)) as ask:
        result = lab.run_experiment(CFG, PREPARED, ROLES, "B", 8000)
        assert result["format"] == "mint-graph-lab/1" and "error" not in result
        assert len(result["edges"]) == 3 and result["diagnostics"]["application_calls"] == 1
        assert "L1: " + TEXT.splitlines()[0] in ask.call_args.args[1]
        assert ask.call_args.kwargs["max_tokens"] == 8000
        assert "error" not in result and ask.call_count == 1
        bad_cfg = SimpleNamespace(**{**vars(CFG), "llm_context_known": False})
        bad = lab.run_experiment(bad_cfg, PREPARED, ROLES, "B", 8000)
        assert bad["error"] == "context_unknown" and ask.call_count == 1
        with patch.object(lab, "dependency_version", return_value=None):
            assert lab.run_experiment(CFG, PREPARED, ROLES, "C", 8000)["error"] == "dependency_missing"
        assert ask.call_count == 1
    print("Graph lab contract passed")


def library_tests():
    # Run only in online optional workflow. Real parsers/aligners, fake LLM.
    assert lab.dependency_version("C") and lab.dependency_version("D")
    neo_response = {"nodes": [
        {"id": "S1", "label": "System", "properties": RAW["nodes"][0] | {"aliases": "Alpha", "evidence_lines": "L1"}},
        {"id": "S2", "label": "System", "properties": RAW["nodes"][1] | {"aliases": "Beta", "evidence_lines": "L1"}}],
        "relationships": [{"start_node_id": "S2", "end_node_id": "S1", "type": "INTERACTS",
                           "properties": {"kind": "Receipt", "phase": "planned", "evidence_lines": "L2"}}]}
    for node in neo_response["nodes"]:
        node["properties"].pop("id")
    lang_response = {"extractions": [
        {"system": "System Alpha", "system_attributes": {"name": "Alpha", "phase": "planned"}},
        {"system": "Beta", "system_attributes": {"name": "Beta", "phase": "planned"}},
        {"interaction": "Beta returns a receipt to Alpha",
         "interaction_attributes": {"source": "Beta", "target": "Alpha", "kind": "Receipt", "phase": "planned"}}]}
    for method, answer in (("C", neo_response), ("D", lang_response)):
        with use_lang("en"), patch.object(lab, "_verify_originals"), \
                patch.object(lab, "ask_llm", return_value=json.dumps(answer)) as ask:
            result = lab.run_experiment(CFG, PREPARED, ROLES, method, 8000)
            assert "error" not in result, (method, result.get("error"), result.get("error_type"))
            assert len(result["nodes"]) == 2 and len(result["edges"]) == 1, method
            assert result["edges"][0]["evidence"], method
            assert result["edges"][0]["source"] == "S2" and result["edges"][0]["target"] == "S1"
            assert ask.call_count == 1, method
    print("Real optional library adapters passed with synthetic LLM")


if __name__ == "__main__":
    base_tests()
    if "--libraries" in sys.argv:
        library_tests()
