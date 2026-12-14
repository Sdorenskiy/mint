"""Exact-anchor review projection and revision invalidation."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint.draft_working_rows import working_rows, carry_review, pack_review, unpack_review, word_rows
from mint.draft_full_word import markdown_headings, suggested_mapping, word_ranges
from mint.draft_full_edit import _patched


def test():
    before = ("# Draft\n## Functions\nIntro.\n\n- Receive data.\n  Keep ID.\n"
              "- Deliver safely.\n\n## Metrics\n| Metric | Value |\n| --- | --- |\n"
              "| Time | 2 s |\n\n## Other\nSame.\n\nSame.\n")
    rows = working_rows(before)
    assert [r["kind"] for r in rows] == ["paragraph", "item", "item", "table", "paragraph", "paragraph"]
    assert len({r["id"] for r in rows}) == len(rows)
    assert all(before[r["start"]:r["end"]] == r["text"] for r in rows)
    assert rows[1]["text"] == "- Receive data.\n  Keep ID."
    assert rows[3]["section"] == ["Draft", "Metrics"]
    decisions = {r["id"]: "accepted" for r in rows}
    assert unpack_review(before, pack_review(before, decisions)) == decisions
    after = before.replace("Receive data.", "Receive new data.")
    kept = carry_review(before, after, decisions)
    assert set(kept) == {rows[0]["id"], rows[2]["id"], rows[3]["id"]}
    assert unpack_review(after, pack_review(before, decisions)) == {}
    assert carry_review(before, before, decisions) == decisions
    changed_table = before.replace("2 s", "3 s")
    assert rows[3]["id"] not in carry_review(before, changed_table, decisions)
    renamed = before.replace("## Functions", "## New functions")
    assert not set(r["id"] for r in rows[:3]) & set(carry_review(before, renamed, decisions))
    assert len(working_rows("## X\n~~"+ "~\n# code heading\n~~~\n\nText.")) == 2
    assert working_rows("## X\nMetric | Value\n--- | ---\nTime | 2 s")[0]["kind"] == "table"


def numbered_items():
    raw = ("# Intro\r\nDo not export.\r\n## Scope\r\n### Details\r\n"
           "12.4.1. Fields:\r\n\r\n- Required\r\n- Optional\r\n\r\n**Source:** R1\r\n"
           "12.4.2. Cancel.\r\n\r\n**Source:** R1\r\n12.4.3. Return.\r\n"
           "Основание: R2\r\n### Excluded\r\nOutside.\r\n")
    sections = [{"index": 3, "title": "Scope"}, {"index": 8, "title": "Excluded"}]
    mapping = suggested_mapping(sections[:1], markdown_headings(raw))
    spans = word_ranges(raw, mapping, sections)
    first, second, third = word_rows(raw, spans)
    assert all(r["kind"] == "requirement" and raw[r["start"]:r["end"]] == r["text"]
               for r in (first, second, third))
    assert "Optional" in first["text"] and first["text"].endswith("R1")
    assert second["text"].endswith("R1") and third["text"].endswith("R2")
    assert len(working_rows(raw)) == 5
    decisions = {first["id"]: "accepted", second["id"]: "clarify", third["id"]: "accepted"}
    for fragment in ("Fields", "Optional", "R1"):
        assert carry_review(raw, raw.replace(fragment, "New", 1), decisions) == {
            second["id"]: "clarify", third["id"]: "accepted"}
    edit = [{"old": "R1", "new": "R3"}]
    fixed = _patched(raw, edit, row_id=second["id"])
    assert fixed.count("R1") == 1 and fixed.index("R3") > fixed.index("Cancel.")
    assert carry_review(raw, fixed, decisions) == {first["id"]: "accepted", third["id"]: "accepted"}
    for target in (None, third["id"], "unknown"):
        try:
            _patched(raw, edit, row_id=target)
        except ValueError:
            continue
        raise AssertionError("Ambiguous or out-of-scope edit")
    assert [r["kind"] for r in working_rows(
        "1) Item\n\nStandalone.\n\n2) Next:\n  1. Nested\n  2. More\nSources: A\n"
        "\n---\n\n- Separate\n\n| X | Y |\n| --- | --- |\n| A | B |")] == [
            "requirement", "paragraph", "requirement", "item", "table"]
    assert len(working_rows("1. One\n 2. Two")) == 2
    for new in ("## Injected heading", "```"):
        try:
            _patched(raw, [{"old": second["text"], "new": new}], row_id=second["id"])
        except ValueError:
            continue
        raise AssertionError("Local replacement changed another section")
    identical = "## Part\n1. Item.\nSource: A\n\n1. Item.\nSource: A"
    assert not carry_review(identical, identical+"\n\nNew.", {working_rows(identical)[0]["id"]: "accepted"})


if __name__ == "__main__":
    test()
    numbered_items()
    print("Working draft rows checks passed")
