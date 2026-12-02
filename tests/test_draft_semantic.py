"""Offline synthetic V3 tests: complete source map, semantic contract, failure visibility."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import draft_semantic as sem
from mint.draft_atomic import prepare_atomic_sources
from mint.kb import source_path
from mint.template_draft import DraftError

RULES = "Relay rejects absent flags; unknown flags stop delivery until clarified."
REJECTED = "Daily archival was proposed but not accepted."
METRIC = "| Latency | 45 | s | Only when Receiver is available |"
SOURCE = ("# Main\n\n" + RULES + "\n\n" + REJECTED +
          "\n\n| Metric | Value | Unit | Conditions |\n| --- | --- | --- | --- |\n" + METRIC +
          "\n\n| Sender | Relay | Receiver |\n| --- | --- | --- |\n| Sender | | Receiver |\n"
          "\n## Other\n\nUnrelated 999 seconds.\n")


def provision(rid, text, kind="functional", actor="", refs=None):
    return {"kind": kind, "text": text, "actor": actor, "refs": [rid] if refs is None else refs}


def reply(rid, *items, status="analyzed"):
    return {"id": rid, "status": status, "provisions": list(items)}


def test_registry_and_run():
    with TemporaryDirectory() as tmp:
        cfg = SimpleNamespace(kb_path=Path(tmp), max_tokens=3000, llm_context_tokens=0)
        name = "private_fixture.md"
        path = source_path(cfg, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(SOURCE, encoding="utf-8")
        prepared = prepare_atomic_sources(cfg, [name])
        with patch.object(sem, "_json") as ask:
            source = sem.build_source_registry(prepared)
            assert not ask.called
        blocks = source["blocks"]
        assert len(blocks) == 5, [b["quote"] for b in blocks]
        spans = {f["id"]: f for f in source["fragments"]}
        for b in blocks:
            assert spans[b["fragment_id"]]["text"][b["start"]:b["end"]] == b["quote"]
            assert b["status"] == "missing" and b["provisions"] == []
        metric = next(b for b in blocks if b["quote"] == METRIC)
        assert metric["fields"]["metric_value"] == "45"
        assert metric["fields"]["condition"] == "Only when Receiver is available"
        assert blocks[3]["table_row"]["layout"] == "uncertain"
        assert set(source["sections"]) == {f["section_id"] for f in source["fragments"]}

        def model(_cfg, stage, payload):
            assert stage == sem.STAGE
            ids = [b["id"] for b in payload["blocks"]]
            assert len(ids) <= sem.BATCH_BLOCKS
            assert not set(ids) & {b["id"] for b in payload["context"]}
            results = []
            for b in payload["blocks"]:
                rid, text = b["id"], b["text"]
                if text == RULES:
                    results.append(reply(rid, provision(rid, "Reject absent flags.", actor="Relay"),
                                         provision(rid, "Stop delivery for unknown flags until clarified.", actor="Relay")))
                elif text == REJECTED:
                    results.append(reply(rid, provision(rid, text, "rejected")))
                elif text == METRIC:
                    results.append(reply(rid, provision(rid, "Latency 45 s only when Receiver is available.", "metric")))
                elif "999" in text:
                    assert not payload["context"]  # not borrowed across section
                    results.append(reply(rid, provision(rid, text, "metric")))
                else:
                    results.append(reply(rid, status="context"))
            return {"items": results}

        with patch.object(sem, "_json", side_effect=model) as ask:
            result = sem.analyze_source_blocks(cfg, prepared)
        assert ask.call_count == result["counts"]["model_windows"]
        assert result["status_counts"] == {"analyzed": 4, "uncertain": 1}
        assert result["kind_counts"] == {"functional": 2, "rejected": 1, "metric": 2}
        assert len(result["blocks"][0]["provisions"]) == 2
        assert result["fragments"] == source["fragments"]
        assert "private_diagnostics" not in result
        report = sem.semantic_diagnostics(result)
        assert report["status_counts"]["uncertain"] == 1
        for secret in ("private_fixture", "Relay", "F1:L", RULES, "999"):
            assert secret not in json.dumps(report)
        selected = [blocks[0]["fragment_id"]]
        with patch.object(sem, "_json", side_effect=lambda c, s, p: {"items": []}):
            missing = sem.analyze_source_blocks(cfg, prepared, selected)
        assert missing["scope"] == "sample"
        assert missing["status_counts"] == {"missing": 2}
        assert [b["quote"] for b in missing["blocks"]] == [RULES, REJECTED]
        with patch.object(sem, "_json", side_effect=DraftError("private exception")):
            failed = sem.analyze_source_blocks(cfg, prepared, selected, extended=True)
        assert failed["status_counts"] == {"error": 2}
        assert failed["private_diagnostics"]["fragments"] == []
        assert "private exception" not in json.dumps(failed)

        def invalid(_cfg, _stage, payload):
            rid = payload["blocks"][0]["id"]
            return {"items": [reply(rid, provision(rid, "Reject absent flags.", actor="Relay"),
                                    provision(rid, "Invented 123 seconds.", actor="Relay"),
                                    provision(rid, "Reject flags.", actor="Invented"),
                                    provision(rid, "Reject flags.", refs=["F999:L1"])),
                              reply("F999:L1", status="context")]}
        with patch.object(sem, "_json", side_effect=invalid):
            partial = sem.analyze_source_blocks(cfg, prepared, selected, extended=True)
        assert partial["status_counts"] == {"partial": 1, "missing": 1}
        assert partial["counts"]["invalid_field"] == 3
        assert partial["counts"]["invalid_range"] == 1
        assert len(partial["blocks"][0]["provisions"]) == 1
        assert partial["private_diagnostics"]["fragments"]
        assert "Invented" not in json.dumps(sem.semantic_diagnostics(partial))
        with patch.object(sem, "_candidate_budget", return_value=10), patch.object(sem, "_json") as ask:
            limited = sem.analyze_source_blocks(cfg, prepared, selected)
        assert not ask.called and limited["status_counts"] == {"limit": 2}
        path.write_text("changed", encoding="utf-8")
        with patch.object(sem, "_json") as ask:
            try:
                sem.analyze_source_blocks(cfg, prepared)
            except DraftError:
                pass
            else:
                raise AssertionError("Stale source accepted")
            assert not ask.called


def test_contract_limits():
    from collections import Counter
    batch = [{"id": "F1:L1", "status": "missing", "provisions": []},
             {"id": "F1:L2", "status": "missing", "provisions": []}]
    payload = {"blocks": [{"id": "F1:L1", "text": "Relay sends records."},
                          {"id": "F1:L2", "text": "Do not archive."}], "context": []}
    sem._apply_reply({"items": [reply("F1:L1", status="context"),
                               reply("F1:L1", status="context"),
                               reply("F1:L2")]}, batch, payload, Counter(), None)
    assert all(b["status"] == "invalid" for b in batch)
    for b in batch:
        b.update(status="missing", provisions=[])
    rows = [provision("F1:L1", "Provision " + "x" * i) for i in range(1, 13)]
    counts = Counter()
    sem._apply_reply({"items": [reply("F1:L1", *rows), reply("F1:L2", status="context")]},
                     batch, payload, counts, None)
    assert counts["response_limit"] == 1 and all(b["status"] == "partial" for b in batch)
    assert len(batch[0]["provisions"]) == 12


if __name__ == "__main__":
    test_registry_and_run()
    test_contract_limits()
    print("V3 semantic regressions passed")
