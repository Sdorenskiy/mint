"""Read-only HTML preview of a previously validated immutable DOCX artifact.

Only static markup and escaped document text are emitted. No embedded media,
links, fields, remote resources, document CSS or pagination are rendered.
"""
from html import escape
from io import BytesIO
import re

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph


def _preview_styles(style):
    seen = set()
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        yield style
        style = style.base_style


def _preview_format(run, paragraph, attr):
    value = getattr(run, attr)
    if value is not None:
        return value
    for style in (*_preview_styles(run.style), *_preview_styles(paragraph.style)):
        value = getattr(style.font, attr)
        if value is not None:
            return value
    return False


def _preview_text(text):
    return escape(text).replace("\n", "<br>").replace("\t", "&#8195;")


def _preview_runs(paragraph):
    parts = []
    for item in paragraph.iter_inner_content():
        # Hyperlink text is shown, but its target is never embedded or opened.
        for run in getattr(item, "runs", [item]):
            text = _preview_text(run.text)
            if _preview_format(run, paragraph, "bold"):
                text = "<strong>" + text + "</strong>"
            if _preview_format(run, paragraph, "italic"):
                text = "<em>" + text + "</em>"
            if _preview_format(run, paragraph, "underline"):
                text = "<u>" + text + "</u>"
            parts.append(text)
    return "".join(parts) or "<br>"


def _preview_properties(paragraph):
    if paragraph._p.pPr is not None:
        yield paragraph._p.pPr
    for style in _preview_styles(paragraph.style):
        if style.element.pPr is not None:
            yield style.element.pPr


def _preview_heading(paragraph):
    for properties in _preview_properties(paragraph):
        outline = properties.find(qn("w:outlineLvl"))
        if outline is not None:
            value = outline.get(qn("w:val"), "")
            if value in "012345" and len(value) == 1:
                return int(value) + 1
    for style in _preview_styles(paragraph.style):
        identity = style.style_id
        match = re.fullmatch(r"Heading([1-9])", identity)
        if match:
            return min(6, int(match[1]))
        if identity == "Title":
            return 1
    return None


def _preview_list(paragraph, numbering):
    """Approximate Word list kind; exact numbering/layout remains in the file."""
    for prop in _preview_properties(paragraph):
        num = prop.find(qn("w:numPr"))
        if num is None:
            continue
        ident = num.find(qn("w:numId"))
        level = num.find(qn("w:ilvl"))
        num_id = ident.get(qn("w:val")) if ident is not None else None
        ilvl = level.get(qn("w:val"), "0") if level is not None else "0"
        if num_id == "0":
            return None
        if num_id is None:
            continue
        return numbering.get((num_id, ilvl), "ul"), num_id, ilvl
    for style in _preview_styles(paragraph.style):
        if style.style_id.startswith("ListBullet"):
            return "ul", style.style_id, "0"
        if style.style_id.startswith("ListNumber"):
            return "ol", style.style_id, "0"
    return None


def _preview_numbering(document):
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    try:
        root = document.part.part_related_by(RT.NUMBERING).element
    except KeyError:
        return {}
    abstracts = {}
    for abstract in root.findall(qn("w:abstractNum")):
        levels = {}
        for lvl in abstract.findall(qn("w:lvl")):
            fmt = lvl.find(qn("w:numFmt"))
            levels[lvl.get(qn("w:ilvl"))] = (
                "ul" if fmt is None or fmt.get(qn("w:val")) in ("bullet", "none") else "ol")
        abstracts[abstract.get(qn("w:abstractNumId"))] = levels
    result = {}
    for num in root.findall(qn("w:num")):
        link = num.find(qn("w:abstractNumId"))
        if link is not None:
            for level, kind in abstracts.get(link.get(qn("w:val")), {}).items():
                result[(num.get(qn("w:numId")), level)] = kind
    return result


def _preview_table(table, numbering):
    parts = ['<div class="mint-word-table"><table>']
    for row in table.rows:
        parts.append("<tr>")
        # Use actual XML cells instead of row.cells, which repeats merged cells.
        for tc in row._tr.tc_lst:
            cell = _Cell(tc, table)
            span = cell.grid_span
            parts.append(f'<td colspan="{span}">' + _preview_blocks(cell.iter_inner_content(), numbering) + "</td>")
        parts.append("</tr>")
    parts.append("</table></div>")
    return "".join(parts)


def _preview_blocks(blocks, numbering):
    parts = []
    active = None
    for block in blocks:
        heading = _preview_heading(block) if isinstance(block, Paragraph) else None
        listing = _preview_list(block, numbering) if isinstance(block, Paragraph) and heading is None else None
        if listing != active:
            if active:
                parts.append(f"</{active[0]}>")
            if listing:
                parts.append(f"<{listing[0]}>")
            active = listing
        if isinstance(block, Table):
            parts.append(_preview_table(block, numbering))
        elif isinstance(block, Paragraph):
            tag = f"h{heading}" if heading else ("li" if listing else "p")
            parts.append(f"<{tag}>" + _preview_runs(block) + f"</{tag}>")
    if active:
        parts.append(f"</{active[0]}>")
    return "".join(parts)


def docx_preview_html(data):
    """Return a structured body preview; caller has already validated the package."""
    document = Document(BytesIO(data))
    # Only our own static stylesheet and escaped text make it to the browser.
    return """<style>
.mint-word-preview {line-height:1.55; overflow-wrap:anywhere;}
.mint-word-preview h1 {font-size:1.65rem;}
.mint-word-preview h2 {font-size:1.35rem;}
.mint-word-preview h3 {font-size:1.15rem;}
.mint-word-preview p {margin:.5em 0;}
.mint-word-preview .mint-word-table {overflow-x:auto; margin:1em 0;}
.mint-word-preview table {border-collapse:collapse; min-width:100%; width:auto;}
.mint-word-preview td {border:1px solid #8a8a8a; padding:.45em .65em; vertical-align:top;}
.mint-word-preview ol,.mint-word-preview ul {padding-left:1.6em;}
</style><article class="mint-word-preview">""" + _preview_blocks(document.iter_inner_content(), _preview_numbering(document)) + "</article>"
