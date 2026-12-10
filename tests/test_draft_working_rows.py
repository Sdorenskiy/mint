"""Exact-anchor review projection and revision invalidation."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint.draft_working_rows import working_rows, carry_review, pack_review, unpack_review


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


if __name__ == "__main__":
    test()
    print("Working draft rows checks passed")
