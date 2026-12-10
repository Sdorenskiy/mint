"""Review rows are exact views of the canonical Markdown, not inferred requirements."""
from collections import Counter
from hashlib import sha256
import json
import re

from .draft_full_word import markdown_headings

STATUSES = ("pending", "accepted", "clarify")


def _row_hash(value):
    return sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def working_rows(markdown):
    """All nonblank non-heading blocks, in original order, with exact offsets.

    A table or fenced block is kept whole. Heading paths and exact content
    determine identity; duplicate anchors are deliberately not transferable.
    No semantic classification or claim of unique requirement coverage.
    """
    if not isinstance(markdown, str):
        raise ValueError("Expected Markdown")
    lines = markdown.splitlines(keepends=True)
    headings = markdown_headings(markdown)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    path, rows = [], []
    start, kind, fence = None, None, None

    def flush(end):
        nonlocal start, kind
        if start is None:
            return
        text = markdown[offsets[start]:offsets[end]].rstrip("\r\n")
        if text.strip():
            section = tuple(t for _, t in path)
            rows.append({"section": list(section), "kind": kind, "text": text,
                         "start": offsets[start], "end": offsets[start] + len(text),
                         "line": start + 1, "anchor": _row_hash([section, kind, text])})
        start, kind = None, None

    for i, line in enumerate(lines):
        stripped = line.strip()
        if fence is not None:
            if re.match(r"^\s{0,3}" + re.escape(fence) + r"{3,}\s*$", line):
                flush(i + 1)
                fence = None
            continue
        if i in headings:
            flush(i)
            h = headings[i]
            path = [(level, title) for level, title in path if level < h["level"]]
            path.append((h["level"], h["title"]))
            continue
        if not stripped:
            flush(i)
            continue
        opening = re.match(r"^\s{0,3}(\x60{3,}|~{3,})", line)
        if opening:
            flush(i)
            start, kind, fence = i, "code", opening.group(1)[0]
            continue
        # Keep GFM tables intact, including tables without outer pipes.
        next_line = lines[i+1].strip() if i+1 < len(lines) else ""
        table = ("|" in stripped and "|" in next_line and
                 bool(re.fullmatch(r"[\s|:\-]+", next_line)) and "---" in next_line)
        if kind == "table" and "|" in stripped:
            continue
        if table or stripped.startswith("|"):
            flush(i)
            start, kind = i, "table"
            continue
        if re.fullmatch(r"(?:-{3,}|\*{3,}|_{3,})", stripped):
            flush(i)
            continue
        if re.match(r"^\s{0,3}(?:[-+*]|\d+[.)])\s+", line):
            flush(i)
            start, kind = i, "item"
        elif kind == "table" or start is None:
            flush(i)
            start, kind = i, "paragraph"
    flush(len(lines))
    counts = Counter(r["anchor"] for r in rows)
    seen = Counter()
    for r in rows:
        a = r["anchor"]
        seen[a] += 1
        r["id"] = a + ":" + str(seen[a])
        r["unique"] = counts[a] == 1
    return rows


def review_state(markdown, decisions=None):
    """Exact-revision decisions; no invented status and no hidden exclusions."""
    rows = working_rows(markdown)
    allowed = {r["id"] for r in rows}
    decisions = decisions if isinstance(decisions, dict) else {}
    return {k: v for k, v in decisions.items()
            if k in allowed and isinstance(v, str) and v in STATUSES[1:]}


def carry_review(before, after, decisions):
    """Keep only uniquely anchored unchanged rows when text changes."""
    old = review_state(before, decisions)
    if before == after:
        return old
    unique_before = {r["id"] for r in working_rows(before) if r["unique"]}
    unique_after = {r["id"] for r in working_rows(after) if r["unique"]}
    return {k: v for k, v in old.items() if k in unique_before & unique_after}


def pack_review(markdown, decisions):
    return {"version": 1, "draft_sha256": sha256(markdown.encode("utf-8")).hexdigest(),
            "decisions": review_state(markdown, decisions)}


def unpack_review(markdown, snapshot):
    if (not isinstance(snapshot, dict) or snapshot.get("version") != 1
            or snapshot.get("draft_sha256") != sha256(markdown.encode("utf-8")).hexdigest()):
        return {}
    return review_state(markdown, snapshot.get("decisions"))
