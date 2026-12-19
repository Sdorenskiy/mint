"""Conservative, local post-answer source checks. Never send data to the agent."""
from dataclasses import dataclass
import re

from .opencode_trace import local_revision

# A backtick-delimited filename can contain spaces; bare filenames must be
# unambiguous tokens. Never interpret paths, URLs or document titles as names.
_FILE = re.compile(r"`([^\n`/\\:]+\.(?:md|txt|pdf|docx))`|(?<![\w/\\:])([\w.-]+\.(?:md|txt|pdf|docx))(?![\w/\\:])", re.I)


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


def _references(answer):
    """Conservative association: same line or a directly following quote block.

    A quote with no unique explicit filename is *not* assigned by guessing.
    This is not a general natural-language citation parser.
    """
    previous = ()
    for line in answer.splitlines():
        names = _names(line)
        if line.strip().startswith(">"):
            bound = names or previous
        else:
            bound = names
        quotes = tuple(_quotes(line))
        if line.strip().startswith(">") and not quotes:
            value = line.strip().lstrip("> ").strip()
            if len(value.split()) >= 4:
                quotes = (value,)
        for quote in quotes:
            yield bound[0] if len(bound) == 1 else "", quote
        if line.strip():
            previous = names if names else (previous if line.strip().startswith(">") else ())


def _norm(value):
    # Typography and whitespace only, no fuzzy matching of facts.
    return " ".join(value.replace("„", "«").replace("“", "»").replace("”", "»").replace("\\|", "|").split())


@dataclass(frozen=True)
class Verification:
    status: str = "unconfirmed"
    sources: tuple = ()
    quotes: tuple = ()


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
    for o in observations:
        if o.revision == revision and path in o.matching_paths:
            for source in o.sources:
                if source.sha256:
                    observed.setdefault(source.name, set()).add(source.sha256)
    sources = {}
    originals = {}
    references = tuple(_references(answer))
    for name in _names(answer):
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
                offset, parts = 0, []
                while offset is not None:
                    if cancel is not None and cancel.is_set():
                        return Verification("cancelled")
                    page = access.read_document(name, offset)
                    if page["source_sha256"] != expected or page["kb_revision"] != revision:
                        raise ValueError()
                    parts.append(page["text"])
                    offset = page["next_offset"]
                originals[name] = _norm("".join(parts))
                sources[name] = "verified"
            except Exception:
                sources[name] = "unavailable"
    checks = []
    for name, quote in references:
        if not name or name not in originals or "…" in quote or "..." in quote:
            state = "unchecked"
        else:
            state = "match" if _norm(quote) in originals[name] else "not_matched"
        checks.append((name, quote, state))
    if local_revision(path) != revision:
        return Verification("changed")
    return Verification("checked", tuple(sources.items()), tuple(checks))
