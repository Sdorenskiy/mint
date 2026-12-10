"""Synthetic assessment provenance, incomplete results and exact revision checks."""
import copy
import json
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import draft_change_analysis as a, draft_full_context as full, draft_reference_context as ref
from mint.draft_working_rows import working_rows
from mint.draft_full_edit import apply_edit
from mint.kb import source_path


def reject(fn):
    try:
        fn()
    except (ValueError, TypeError, KeyError):
        return
    raise AssertionError("Expected rejection")


def test():
    with TemporaryDirectory() as tmp:
        cfg=SimpleNamespace(kb_path=Path(tmp)/"kb",max_query_chars=600,cascade_split_chars=600,
                            llm_context_known=True,llm_context_tokens=100000,max_tokens=4000,llm_model="mock")
        base="Target shall accept JSON."
        wiki="Target currently accepts XML only. JSON parser is not implemented."
        for name,text in (("base.md",base),("wiki.md",wiki)):
            p=source_path(cfg,name)
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text(text,encoding="utf-8")
        hashes={n:sha256(source_path(cfg,n).read_bytes()).hexdigest() for n in ("base.md","wiki.md")}
        prepared={"hashes":{"base.md":hashes["base.md"]},"revisions":{"base.md":full._digest(base)},
                  "markdown":{"base.md":base},"template":"template","template_hash":"T",
                  "sections":[{"index":1,"title":"Requirements"}]}
        roles={"base.md":"need"}
        context={"target":"Target","objective":"","scope":"","participants":""}
        draft={"format":"mint-full-context/1","markdown":"## Requirements\n- Accept JSON.\n- Keep ID.",
               "context":context,"roles":roles,"source_hashes":prepared["hashes"],
               "parsed_hashes":prepared["revisions"],"template_hash":"T","selected":["C1"],
               "functions":[{"id":"C1","name":"Receive","description":"Receive data"}],
               "selected_sections":[{"index":1,"title":"Requirements"}],"general":False,"model":"mock"}
        ids=[r["id"] for r in working_rows(draft["markdown"])]
        snap=SimpleNamespace(parent_store={"p":{"source":"wiki.md","text":wiki,"heading_path":"Current"}},
                             documents={"wiki.md":{"source_sha256":hashes["wiki.md"]}})
        with patch.object(ref,"load_kb_snapshot",return_value=snap), patch.object(ref,"search_parent_child",return_value=([{"ids":["p"]}],[])):
            pack=ref.retrieve_reference_context(cfg,prepared,"Target",["Receive"],["wiki.md"])
            draft["reference_context"]=pack
            record={"id":ids[0],"verdict":"development","as_is":"XML only","to_be":"JSON",
                    "change":"Add JSON parser","reason":"Explicit documented gap",
                    "project":[{"source":"D1","quote":base}],"wiki":[{"source":"W1","quote":wiki}]}
            def answer(system,content,cfg,**kwargs):
                payload=json.loads(content)
                assert payload["documents"][0]["markdown"]==base
                assert payload["reference_context"]==pack
                assert payload["draft"]==draft["markdown"]
                assert [row["id"] for row in payload["items"]]==ids
                return json.dumps({"items":[record]})
            with patch.object(full,"ask_llm",side_effect=answer):
                result,_=a.assess_draft_changes(cfg,prepared,roles,draft,ids)
            assert result["rows"][ids[0]]["verdict"]=="development"
            assert result["rows"][ids[1]]["technical_status"]=="missing"
            assert result["rows"][ids[1]]["verdict"]=="clarify"
            draft["change_analysis"]=result
            assert a.validate_change_analysis(cfg,prepared,roles,draft,result)==result
            for key in ("project","wiki"):
                bad={**record,key:[]}
                parsed,_=a.parse_change_analysis(json.dumps({"items":[bad]}),ids,{"D1":base},{"W1":wiki})
                assert parsed[ids[0]]["technical_status"]=="invalid"
            parsed,_=a.parse_change_analysis(json.dumps({"items":[record,record]}),ids,{"D1":base},{"W1":wiki})
            assert parsed[ids[0]]["technical_status"]=="duplicate"
            bad=copy.deepcopy(result)
            bad["rows"][ids[0]]["wiki"][0]["quote"]="invented"
            reject(lambda:a.validate_change_analysis(cfg,prepared,roles,draft,bad))
            revised=apply_edit(cfg,prepared,roles,draft,{"base_sha256":full._digest(draft["markdown"]),
                         "edits":[{"old":"Keep ID.","new":"Preserve ID."}],"diagnostics":{}})
            assert "change_analysis" not in revised
            reject(lambda:a.validate_change_analysis(cfg,prepared,roles,revised,result))
            # No baseline: even plausible development cannot pass the evidence gate.
            parsed,_=a.parse_change_analysis(json.dumps({"items":[record]}),ids,{"D1":base},{})
            assert parsed[ids[0]]["verdict"]=="clarify"


if __name__=="__main__":
    test()
    print("Change assessment checks passed")
