"""Review rows are exact views of the canonical Markdown, not inferred requirements."""
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
import json
import re

from .draft_full_word import markdown_headings

STATUSES = ("pending", "accepted", "clarify")


def _row_hash(value):
    return sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


_NUMBER = re.compile(r"^([ ]{0,3})(?:\*\*|__)?(?:\d+(?:\.\d+)+(?:[.)])?|\d+[.)])(?:\*\*|__)?[ \t]+")
_BULLET = re.compile(r"^\s*[-+*][ \t]+")
_SOURCE = re.compile(r"^(?:\*\*|__)?(?:основани[ея]|источник[и]?|ссылк[аи]|sources?|references?|basis|evidence)(?:\*\*|__)?\s*:", re.I)


def _group_items(markdown, rows):
    """Join only structural dependants. Do not guess boundaries of ordinary prose."""
    result = []
    active = None
    for row in rows:
        value = row["text"]
        marker = _NUMBER.match(value)
        if active and row["kind"] not in ("table", "code"):
            gap = markdown[active["end"]:row["start"]]
            indented = len(value) - len(value.lstrip(" ")) >= active["indent"] + (2 if marker else 1)
            source = _SOURCE.match(value.strip())
            bullet = _BULLET.match(value)
            if (not gap.strip() and active["section"] == row["section"]
                    and (source or (not active["sources"] and
                         (indented or (bullet and (active["list"] or gap.count("\n") <= 1)))))):
                active["end"] = row["end"]
                active["sources"] |= bool(source)
                active["list"] |= bool(bullet)
                continue
        active = None
        if marker and row["kind"] == "item":
            active = row
            row.update(indent=len(marker[1]), sources=False, list=value.rstrip().endswith(":"))
        result.append(row)
    for row in result:
        if "indent" in row:
            del row["indent"], row["sources"], row["list"]
            row["kind"] = "requirement"
            row["text"] = markdown[row["start"]:row["end"]]
        row["anchor"] = _row_hash([row["section"], row["kind"], row["text"]])
    return result


def working_rows(markdown):
    """All nonblank non-heading blocks, in original order, with exact offsets.

    Numbered items include dependent lists and sources. Tables and fences stay whole. Heading paths and exact content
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
                         "line": start + 1})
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
        if _NUMBER.match(line) or _BULLET.match(line):
            flush(i)
            start, kind = i, "item"
        elif kind == "table" or start is None:
            flush(i)
            start, kind = i, "paragraph"
    flush(len(lines))
    rows = _group_items(markdown, rows)
    counts = Counter(r["anchor"] for r in rows)
    seen = Counter()
    for r in rows:
        a = r["anchor"]
        seen[a] += 1
        r["id"] = a + ":" + str(seen[a])
        r["unique"] = counts[a] == 1
    return rows


def word_rows(markdown, ranges):
    """Project canonical rows into the same bodies and order as Word."""
    rows = working_rows(markdown)
    if ranges is None:
        return rows
    lines = [r["line"] - 1 for r in rows]
    return [row for start, end in ranges.values()
            for row in rows[bisect_right(lines, start):bisect_right(lines, end - 1)]]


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
