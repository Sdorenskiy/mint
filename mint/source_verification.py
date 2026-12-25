"""Conservative, local post-answer source checks. Never send data to the agent."""
from dataclasses import dataclass
import re
from typing import Protocol

from .mcp_diagnostics import local_revision

# A backtick-delimited filename can contain spaces; bare filenames must be
# unambiguous tokens. Never interpret paths or URLs as filenames.
_FILE = re.compile(r"`([^\n`/\\:]+\.(?:md|txt|pdf|docx))`|(?<![\w/\\:])([\w.-]+\.(?:md|txt|pdf|docx))(?![\w/\\])", re.I)


def _names(text):
    return tuple(dict.fromkeys(a or b for a, b in _FILE.findall(text)))


def _quotes(line):
    # Balanced Russian quotes, preserving nested quoted names.
    depth = 0
    start = 0
    for i, ch in enumerate(line):
        if ch == "«":
            if depth == 0:
                start = i + 1
            depth += 1
        elif ch == "»" and depth:
            depth -= 1
            if depth == 0:
                value = line[start:i]
                if len(value.split()) >= 4:
                    yield value


def _references(answer, aliases=None, *, detailed=False):
    """Conservative association: same line or a directly following quote block.

    An exact filename or observed original title/ID may identify a source.
    Ambiguous or conflicting references are not assigned by guessing.
    This is not a general natural-language citation parser.
    """
    previous, prior_label = (), ""
    for line in answer.splitlines():
        names = _names(line)
        if not line.strip().startswith(">") and aliases is not None:
            candidates = aliases(line)
            if not names:
                names = candidates
            elif candidates and set(names) != set(candidates):
                names = tuple(dict.fromkeys(names + candidates))
        if line.strip().startswith(">"):
            bound = names or previous
            label = line if names else prior_label
        else:
            bound, label = names, line
        quotes = tuple(_quotes(line))
        if line.strip().startswith(">") and not quotes:
            value = line.strip().lstrip("> ").strip()
            if len(value.split()) >= 4:
                quotes = (value,)
        for quote in quotes:
            pair = (bound[0] if len(bound) == 1 else "", quote)
            yield (*pair, label) if detailed else pair
        if line.strip():
            previous, prior_label = bound, label


def _norm(value):
    # Only paired Markdown emphasis, typographic quotes and whitespace. No fuzzy match.
    value = re.sub(r"\*\*([^*]+)\*\*", r"\1", value)
    value = re.sub(r"`([^`\n]+)`", r"\1", value)
    value = value.translate(str.maketrans({c: '"' for c in '«»„“”'}))
    return " ".join(value.replace("\\|", "|").split())


# Recognize only explicit metadata in verified originals, not inferred titles.
_META = re.compile(r"^(?:Документ|Document):\s*([^·\n]+?)\s*·\s*(?:редакция|revision)\s+([\w.]+)\s*$", re.M | re.I)
_REV = re.compile(r"\b(?:ред(?:акция)?\.?|revision|rev\.?)\s*([0-9]+(?:\.[0-9]+)*)", re.I)


def _identity(text):
    heading = re.search(r"^#\s+(.+)$", text, re.M)
    meta = _META.search(text)
    return (_norm(heading.group(1)) if heading else "",
            meta.group(1).strip() if meta else "",
            meta.group(2) if meta else "")


def _aliases(identities, line):
    # Do not resolve IDs mentioned only inside quoted evidence. A title quoted
    # as a citation label is allowed, unlike a document ID inside a quote.
    quoted = tuple(_norm(q) for q in _quotes(line))
    clean = _norm(line)
    unquoted = _norm(re.sub(r'«[^«»]*»', ' ', line))
    revisions = set(_REV.findall(unquoted))
    # Explicit filenames must also agree with an explicitly cited revision.
    # A missing revision in the verified original cannot establish agreement.
    explicit = _names(line)
    if revisions and explicit and (len(revisions) != 1 or any(
            name not in identities or identities[name][2] not in revisions
            for name in explicit)):
        return ("",)
    by_id = []
    titles = []
    seen_codes = set()
    seen_id = False
    seen_title = False
    for name, (title, code, revision) in identities.items():
        if code and re.search(r"(?<![\w-])" + re.escape(code) + r"(?![\w-])", unquoted):
            seen_id = True
            seen_codes.add(code)
            if not revisions or revision in revisions:
                by_id.append(name)
        if title and (title in quoted or ('"' + title + '"' in clean)
                      or (len(title.split()) >= 3 and re.search(
                          r"(?<!\w)" + re.escape(title) + r"(?!\w)", unquoted))):
            seen_title = True
            if not revisions or revision in revisions:
                titles.append(name)
    if len(seen_codes) > 1 or (len(revisions) > 1 and (seen_id or seen_title)):
        return ("",)
    if seen_id:
        # Empty sentinel indicates conflicting metadata, even if an explicit
        # filename was also present. Never choose the quote that happens to match.
        if seen_title:
            common = set(by_id) & set(titles)
            return tuple(sorted(common)) if common else ("",)
        return tuple(by_id) or ("",)
    return (tuple(titles) or ("",)) if seen_title else ()


@dataclass(frozen=True)
class Verification:
    status: str = "unconfirmed"
    sources: tuple = ()
    quotes: tuple = ()
    locations: tuple = ()


class SourceVerifier(Protocol):
    """Independent providers must bind evidence to their own immutable source IDs."""
    def __call__(self, answer: str, observations: tuple, cancel=None) -> Verification: ...


def _quote_state(quote, original):
    text = _norm(quote)
    if not text:
        return "insufficient"
    if text in original:
        return "match"
    # An explicit omission is partial only when both substantial anchors occur in order.
    parts = [p.strip() for p in re.split(r"\[?(?:…|\.{3})\]?", text)]
    if len(parts) == 1:
        return "not_matched"
    if any(len(p.split()) < 2 for p in parts):
        return "insufficient"
    offset = 0
    for part in parts:
        index = original.find(part, offset)
        if index < 0:
            return "not_matched"
        offset = index + len(part)
    return "partial"


def _section(blocks, quote):
    """Only report one unambiguous Markdown heading, never infer a section number."""
    needle = _norm(quote)
    matches = [heading for body, heading in blocks if needle in body]
    if len(matches) != 1:
        return ""
    heading = re.match(r"^#{1,6}[ \t]+([^\n]+)", matches[0])
    return heading.group(1).strip() if heading else ""


def _unbound(label, identities):
    clean = re.sub(r'«[^«»]*»', ' ', label)
    revisions = set(_REV.findall(clean))
    names = _names(clean)
    candidates = names or _aliases(identities, _REV.sub("", clean))
    if len(revisions) == 1 and candidates:
        actual = {identities.get(n, ("", "", ""))[2] for n in candidates}
        if "" in actual:
            return "", "insufficient"
        if not actual & revisions:
            return candidates[0] if len(candidates) == 1 else "", "revision_mismatch"
    return "", "unknown_source"


def verify_answer(answer, observations, cancel=None):
    """Read only observed hash-bound originals of one stable local snapshot.

    Existence in its manifest is not proof of permission, retrieval or citation
    correctness. Unrecognized/ambiguous evidence is never silently accepted.
    """
    try:
        return _verify(answer, observations, cancel)
    except Exception:
        return Verification("unavailable")


def _verify(answer, observations, cancel):
    revisions = {o.revision for o in observations if o.revision}
    paths = {p for o in observations for p in o.matching_paths}
    if len(revisions) != 1 or len(paths) != 1:
        return Verification()
    revision, path = next(iter(revisions)), next(iter(paths))
    if local_revision(path) != revision:
        return Verification("changed")
    from .config import Settings
    from .wiki_mcp import WikiAccess
    access = WikiAccess(Settings(kb_dir=path))
    if access.revision != revision:
        return Verification("changed")
    observed = {}
    alias_candidates = set()
    for o in observations:
        if (o.revision == revision and path in o.matching_paths and o.state == "completed"
                and o.result_status != "error" and o.operation in ("list_documents", "search", "read_document")):
            for source in o.sources:
                if source.sha256:
                    observed.setdefault(source.name, set()).add(source.sha256)
                    if o.operation in ("search", "read_document"):
                        alias_candidates.add(source.name)
    sources = {}
    originals, raw_originals = {}, {}
    explicit = _names(answer)
    # Alias lookup is based on observed search/read results, not an exhaustive
    # scan of a potentially very large list_documents manifest.
    identities = {}
    extra = sorted(alias_candidates - set(explicit))
    for name in (*explicit, *extra):
        if cancel is not None and cancel.is_set():
            return Verification("cancelled")
        if name not in access.documents:
            sources[name] = "not_indexed"
        elif len(observed.get(name, ())) != 1:
            sources[name] = "not_observed"
        else:
            expected = next(iter(observed[name]))
            if access.documents[name].get("source_sha256") != expected:
                sources[name] = "unavailable"
                continue
            try:
                # Existing WikiAccess verifies original bytes and snapshot per page.
                offset, parts, total = 0, [], None
                while offset is not None:
                    if cancel is not None and cancel.is_set():
                        return Verification("cancelled")
                    page = access.read_document(name, offset)
                    if page["source_sha256"] != expected or page["kb_revision"] != revision:
                        raise ValueError()
                    if (page["offset"] != offset or not page["text"] or page["source"] != name
                            or (total is not None and page["total_chars"] != total)):
                        raise ValueError()
                    total = page["total_chars"]
                    end = offset + len(page["text"])
                    if end > total or page["next_offset"] != (end if end < total else None):
                        raise ValueError()
                    parts.append(page["text"])
                    offset = page["next_offset"]
                raw_text = "".join(parts)
                identities[name] = _identity(raw_text)
                raw_originals[name] = raw_text
                originals[name] = _norm(raw_text)
                sources[name] = "verified"
            except Exception:
                sources[name] = "unavailable"
    checks, locations, sections = [], [], {}
    for name, quote, label in _references(answer, lambda line: _aliases(identities, line), detailed=True):
        if not name:
            name, state = _unbound(label, identities)
        elif name not in originals:
            state = "insufficient"
        else:
            state = _quote_state(quote, originals[name])
        checks.append((name, quote, state))
        section = ""
        if state == "match":
            if name not in sections:
                sections[name] = [(_norm(block), block.splitlines()[0] if block else "")
                                  for block in re.split(r"(?m)^(?=#{1,6}[ \t])", raw_originals.pop(name))]
            section = _section(sections[name], quote)
        locations.append((identities.get(name, ("", "", ""))[2], section))
    referenced = set(explicit) | {name for name, _, _ in checks if name}
    sources = {name: state for name, state in sources.items() if name in referenced}
    if local_revision(path) != revision:
        return Verification("changed")
    return Verification("checked", tuple(sources.items()), tuple(checks), tuple(locations))
