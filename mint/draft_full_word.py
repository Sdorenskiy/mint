"""Deterministic Word export from an accepted Markdown revision.

Only explicitly mapped, safe template bodies can change. No model calls,
no arbitrary code execution, no automatic cover/signature/table replacement.
"""
import io
import re
from hashlib import sha256

from docx.oxml import OxmlElement
from docx.enum.style import WD_STYLE_TYPE

from .draft_full_review import validate_draft
from .draft_section_pilot import _open, _section_targets
from .i18n import tr
from .template_draft import DraftError


_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_BULLET = re.compile(r"^\s{0,3}[-+*]\s+(.+)$")
_NUMBER = re.compile(r"^\s{0,3}(?:\d+(?:\.\d+)*[.)]|\d+(?:\.\d+)+)\s+.+$")
_DIVIDER = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_INLINE = re.compile(r"(\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|`[^`\n]+`)")
_SEPARATOR = re.compile(r":?-{3,}:?")


def _title(text):
    return " ".join(text.replace("**", "").replace("__", "").split()).strip(". ").casefold()


def markdown_headings(markdown):
    """Return exact line IDs; fenced code is not a document section."""
    headings = {}
    fence = None
    for i, line in enumerate(markdown.splitlines()):
        marker = re.match(r"^\s{0,3}(\x60{3,}|~{3,})", line)
        if marker:
            char = marker.group(1)[0]
            if fence is None:
                fence = char
            elif fence == char:
                fence = None
            continue
        m = _HEADING.fullmatch(line) if fence is None else None
        if m:
            headings[i] = {"title": m.group(2), "level": len(m.group(1))}
    return headings


def suggested_mapping(sections, headings):
    result = {}
    for section in sections:
        found = [i for i, h in headings.items() if _title(h["title"]) == _title(section["title"])]
        if len(found) == 1:
            result[section["index"]] = found[0]
    return result


def _cells(line):
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith(r"\|"):
        text = text[:-1]
    return [x.strip().replace(r"\|", "|") for x in re.split(r"(?<!\\)\|", text)]


def _table_start(lines, i):
    if i + 1 >= len(lines) or "|" not in lines[i] or "|" not in lines[i + 1]:
        return False
    headers, separators = _cells(lines[i]), _cells(lines[i + 1])
    return (len(headers) >= 2 and len(headers) == len(separators)
            and all(_SEPARATOR.fullmatch(s) for s in separators))


def _blocks(lines):
    """Small explicit GFM subset; refuse ambiguous tables and fenced code."""
    out, i, prose = [], 0, []

    def flush():
        if prose:
            out.append(("paragraph", "\n".join(prose)))
            prose.clear()

    while i < len(lines):
        line = lines[i]
        if re.match(r"^\s{0,3}(\x60{3,}|~{3,})", line):
            raise ValueError("Fenced code is outside the Word export format")
        if not line.strip() or _DIVIDER.fullmatch(line):
            flush()
        elif _table_start(lines, i):
            flush()
            rows = [_cells(line)]
            width = len(rows[0])
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                if _table_start(lines, i):
                    break  # Consecutive tables are distinct even without a blank line.
                cells = _cells(lines[i])
                if len(cells) != width:
                    raise ValueError("Inconsistent table columns")
                rows.append(cells)
                i += 1
            out.append(("table", rows))
            continue
        elif line.strip().startswith("|"):
            raise ValueError("Unsupported or incomplete Markdown table")
        elif _HEADING.fullmatch(line):
            flush()
            out.append(("subheading", _HEADING.fullmatch(line).group(2)))
        elif _BULLET.fullmatch(line):
            flush()
            out.append(("bullet", _BULLET.fullmatch(line).group(1)))
        elif _NUMBER.fullmatch(line):
            flush()
            # Preserve explicit numbers/IDs instead of letting Word renumber them.
            out.append(("paragraph", line.strip()))
        else:
            prose.append(line.strip())
        i += 1
    flush()
    if not out:
        raise ValueError("Empty section")
    return out


def _inline(paragraph, text, bold=False):
    for piece in _INLINE.split(text):
        if not piece:
            continue
        if (piece.startswith("**") and piece.endswith("**")) or (
                piece.startswith("__") and piece.endswith("__")):
            paragraph.add_run(piece[2:-2]).bold = True
        elif piece.startswith("*") and piece.endswith("*") and len(piece) > 2:
            run = paragraph.add_run(piece[1:-1])
            run.italic = True
            if bold:
                run.bold = True
        elif piece.startswith("\x60") and piece.endswith("\x60"):
            run = paragraph.add_run(piece[1:-1])
            if bold:
                run.bold = True
        else:
            run = paragraph.add_run(piece)
            if bold:
                run.bold = True


def _body_style(doc, target):
    """Use the template's safe empty body style, never the heading/instruction style."""
    blank = target.get("anchor")
    style = blank.style if blank is not None else doc.styles["Normal"]
    candidate = style
    seen = set()
    while candidate is not None and candidate.style_id not in seen:
        seen.add(candidate.style_id)
        if candidate.element.xpath("./w:pPr/w:numPr | ./w:pPr/w:outlineLvl"):
            return doc.styles["Normal"]
        candidate = candidate.base_style
    return style


def _write_blocks(doc, target, blocks):
    # Existing heading, fixed adjacent content and blank paragraphs stay untouched.
    anchor = target["heading"]._p
    body_style = _body_style(doc, target)
    table_style = doc.styles.default(WD_STYLE_TYPE.TABLE)
    counts = {"paragraphs": 0, "tables": 0}
    for kind, value in blocks:
        if kind == "table":
            table = doc.add_table(rows=len(value), cols=len(value[0]))
            if table_style is not None and table_style.style_id != "TableNormal":
                table.style = table_style
            elif "Table Grid" in doc.styles:
                table.style = doc.styles["Table Grid"]
            table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
            for r, row in enumerate(value):
                for c, text in enumerate(row):
                    _inline(table.cell(r, c).paragraphs[0], text, bold=r == 0)
            element = table._tbl
            counts["tables"] += 1
        else:
            p = doc.add_paragraph(style=body_style)
            if kind == "bullet":
                if "List Bullet" in doc.styles:
                    p.style = doc.styles["List Bullet"]
                else:
                    p.add_run("• ")
            if kind == "subheading":
                p.paragraph_format.keep_with_next = True
                p.paragraph_format.keep_together = True
            _inline(p, value, bold=kind == "subheading")
            element = p._p
            counts["paragraphs"] += 1
        anchor.addnext(element)
        anchor = element
    for p in target["remove"]:
        p._p.getparent().remove(p._p)
    return counts


def word_ranges(markdown, mapping, sections):
    """Zero-based [heading, end) ranges, in template order. Shared by UI and DOCX."""
    headings = markdown_headings(markdown)
    known = {_title(section["title"]) for section in sections}
    used = set(mapping.values())
    if len(used) != len(mapping) or not used.issubset(headings):
        raise ValueError("Invalid heading mapping")
    ends = [len(markdown.splitlines())] * 7
    boundaries = {}
    for i in reversed(headings):
        level = headings[i]["level"]
        if i in used:
            boundaries[i] = ends[level]
        # Any selected or known template heading terminates every earlier body.
        first = 1 if i in used or _title(headings[i]["title"]) in known else level
        for depth in range(first, 7):
            ends[depth] = i
    return {idx: (mapping[idx], boundaries[mapping[idx]]) for idx in sorted(mapping)}


def word_body_blocks(markdown, ranges):
    """Shared structural preflight and export plan, without writing a document."""
    lines = markdown.splitlines()
    planned, invalid = {}, []
    for idx, (start, end) in ranges.items():
        try:
            blocks = _blocks(lines[start + 1:end])
            if not any(kind != "subheading" for kind, _ in blocks):
                raise ValueError("Empty section")
        except ValueError:
            invalid.append(idx)
        else:
            planned[idx] = blocks
    return planned, invalid


def export_word(cfg, template, prepared, roles, draft, mapping):
    snapshot = validate_draft(cfg, prepared, roles, draft)
    if sha256(template).hexdigest() != snapshot["template_hash"]:
        raise ValueError("Template changed")
    doc = _open(template)
    targets = _section_targets(doc)
    selected = {s["index"]: s["title"] for s in snapshot["selected_sections"]}
    if (not isinstance(mapping, dict) or not mapping or not set(mapping) <= set(selected)
            or any(type(i) is not int for i in mapping.values())
            or len(set(mapping.values())) != len(mapping)):
        raise ValueError("Invalid section mapping")
    headings = markdown_headings(snapshot["markdown"])
    ranges = word_ranges(snapshot["markdown"], mapping, targets.values())
    for idx, line in mapping.items():
        target = targets.get(idx)
        if (not target or target["title"] != selected[idx]
                or target["status"] not in {"empty", "instruction"} or line not in headings):
            raise ValueError("Unsafe section mapping")
    planned, invalid = word_body_blocks(snapshot["markdown"], ranges)
    if invalid:
        raise ValueError("Empty section or unsupported Markdown structure")
    report = {"draft_sha256": sha256(snapshot["markdown"].encode("utf-8")).hexdigest(),
              "sections": [], "omitted_selected": [selected[i] for i in selected if i not in mapping],
              "requires_expert_review": True}
    for idx in sorted(planned):
        counts = _write_blocks(doc, targets[idx], planned[idx])
        report["sections"].append({"index": idx, "title": selected[idx],
                                   "markdown_heading": headings[mapping[idx]]["title"], **counts})
    stream = io.BytesIO()
    doc.save(stream)
    content = stream.getvalue()
    _open(content)  # basic package/read-back check, not visual or semantic acceptance
    validate_draft(cfg, prepared, roles, draft)
    return content, report
