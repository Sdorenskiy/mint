"""Synthetic RAG reference scope, source revision and generation integration."""
import copy
import json
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import draft_reference_context as r, draft_full_context as full, draft_full_review as review
from mint.kb import source_path


def test():
    with TemporaryDirectory() as tmp:
        cfg = SimpleNamespace(kb_path=Path(tmp)/"kb", max_query_chars=600, cascade_split_chars=600,
                              llm_context_known=True,llm_context_tokens=100000,max_tokens=4000,llm_model="mock")
        texts={"base.md":"Target receives data.", "wiki.md":"Target accepts reports.",
               "legacy.md":"Old information.", "other.md":"Not selected."}
        for name,text in texts.items():
            path=source_path(cfg,name)
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(text,encoding="utf-8")
        hashes={n:sha256(source_path(cfg,n).read_bytes()).hexdigest() for n in texts}
        parents={str(i):{"source":n,"text":t,"heading_path":"Overview"}
                 for i,(n,t) in enumerate(texts.items())}
        snap=SimpleNamespace(parent_store=parents,documents={n:{"source_sha256":h}
                             for n,h in hashes.items() if n!="legacy.md"})
        prepared={"hashes":{"base.md":hashes["base.md"]},"revisions":{"base.md":full._digest(texts["base.md"])},
                  "markdown":{"base.md":texts["base.md"]},"template":"template","template_hash":"T1",
                  "sections":[{"index":1,"title":"Requirements"}]}
        roles={"base.md":"need"}
        def search(query,cfg,**kwargs):
            assert kwargs["allow_sources"] == {"wiki.md"}
            # Deliberately include unapproved IDs: caller must still reject them.
            return [{"ids":["0","1","2","3"]}], []
        with patch.object(r,"load_kb_snapshot",return_value=snap), patch.object(r,"search_parent_child",side_effect=search):
            pack=r.retrieve_reference_context(cfg,prepared,"Target",["Receive"],["wiki.md","legacy.md"])
            assert len(pack["rows"])==1 and pack["rows"][0]["source"]=="wiki.md"
            assert pack["unverified_sources"]==["legacy.md"] and pack["omitted_fragments"]==3
            assert r.validate_reference_context(cfg,prepared,pack)==pack
            tampered=copy.deepcopy(pack)
            tampered["rows"][0]["indexed_excerpt"]="invented"
            try:r.validate_reference_context(cfg,prepared,tampered)
            except ValueError:pass
            else:raise AssertionError("Tampered reference accepted")
            context={"target":"Target","objective":"","scope":"","participants":""}
            catalogue={"signature":full._signature(prepared,roles),"context":context,
                       "functions":{"C1":{"name":"Receive","description":"Receive data"}},"diagnostics":{}}
            def answer(system,content,cfg,**kw):
                payload=json.loads(content)
                assert payload["documents"][0]["markdown"]==texts["base.md"]
                assert payload["reference_context"]==pack
                return "## Requirements\nReceive data."
            with patch.object(full,"ask_llm",side_effect=answer):
                draft=full.generate_full_context(cfg,prepared,roles,catalogue,context,["C1"],[1],
                                                reference_context=pack)
            assert review.validate_draft(cfg,prepared,roles,draft)["reference_context"]==pack
            from mint.draft_full_edit import discuss_draft, propose_edit
            table = "| Function | Source |\n|---|---|\n| Receive | W1 |\n| Deliver | W1 |\n| Retry | W1 |\n| State | W1 |"
            with patch.object(full, "ask_llm", return_value=table) as call:
                reply = discuss_draft(cfg, prepared, roles, draft, "Compare four functions with Wiki")
                assert reply["message"] == table and not reply["edits"]
                assert call.call_count == 1 and json.loads(call.call_args.args[1])["reference_context"] == pack
                assert call.call_args.args[0] == full.resolve_system_prompt("draft_document_dialog")
                assert call.call_args.kwargs["history"] == []
                past = {"instruction": "Compare four functions with Wiki", "message": table,
                        "status": "answered", "base_sha256": reply["base_sha256"], "row_id": None}
                second = discuss_draft(cfg, prepared, roles, draft, "Show the table", history=[past])
                assert second["message"] == table and not second["edits"]
                assert call.call_args.args[1] == "Show the table"
                messages = call.call_args.kwargs["history"]
                assert [m["role"] for m in messages] == ["user", "assistant"]
                initial = json.loads(messages[0]["content"])
                assert initial["instruction"] == past["instruction"] and initial["reference_context"] == pack
                assert initial["documents"][0]["markdown"] == texts["base.md"]
                assert initial["history_statuses"][0]["status"] == "answered" and "discussion_history" not in initial
                assert messages[1]["content"] == table
                try:
                    propose_edit(cfg, prepared, roles, draft, "Change a clause")
                except Exception as exc:
                    from mint.template_draft import DraftError
                    assert isinstance(exc, DraftError)
                else:
                    raise AssertionError("Markdown accepted in edit mode")
            source_path(cfg,"wiki.md").write_text("changed",encoding="utf-8")
            try:r.validate_reference_context(cfg,prepared,pack)
            except ValueError:pass
            else:raise AssertionError("Stale reference accepted")
            try:r.retrieve_reference_context(cfg,prepared,"Target",[],["base.md"])
            except ValueError:pass
            else:raise AssertionError("Base accepted as reference")


if __name__=="__main__":
    test()
    print("Reference context checks passed")
