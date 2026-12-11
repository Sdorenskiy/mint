"""Bounded evidence retrieval from the selected graph and the existing text RAG.

No generated Cypher, no model answer, no inferred paths. Active snapshots are
operator-selected, not verified deployment. Source names and exact source hashes
must agree with the current originals before any claim is returned.
"""
import json
import re
import unicodedata

from . import graph_catalog as catalog
from . import graph_view as view
from . import neo4j_graph_store as db

GRAPH_SEARCH_MODES = ("text", "graph", "hybrid")
GRAPH_SEARCH_PHASES = ("all", "current", "planned", "unknown")
MAX_GRAPH_SEARCH_SEEDS = 6
MAX_GRAPH_SEARCH_CANDIDATES = 64
MAX_GRAPH_SEARCH_ROWS = 16
MAX_GRAPH_SEARCH_BYTES = 48 * 1024
MAX_GRAPH_TEXT_BASE_ROWS = 12
MAX_GRAPH_TEXT_EXTRA_ROWS = 6
MAX_GRAPH_TEXT_BYTES = 48 * 1024
MAX_GRAPH_QUERY_CHARS = 600


def _graph_words(value):
    return re.findall(r"\w+", unicodedata.normalize("NFC", value).casefold())


def _graph_contains(words, phrase):
    n = len(phrase)
    return bool(n and any(words[i:i+n] == phrase for i in range(len(words)-n+1)))


def _graph_seeds(question, candidates, focus):
    groups = {c["resolved_id"] for c in candidates}
    if focus is not None:
        if focus not in groups:
            raise ValueError("Unknown active graph focus")
        return [focus], False
    words = _graph_words(question)
    matches = {}
    for c in candidates:
        phrase = _graph_words(c["name_key"])
        if _graph_contains(words, phrase):
            root = c["resolved_id"]
            matches[root] = max(matches.get(root, 0), len(phrase))
    roots = sorted(matches, key=lambda k: (-matches[k], k))
    return roots[:MAX_GRAPH_SEARCH_SEEDS], len(roots) > MAX_GRAPH_SEARCH_SEEDS


def _graph_json_size(value):
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"))


def _graph_safe_source(name):
    return (isinstance(name, str) and bool(name) and name not in {".", ".."}
            and "/" not in name and "\\" not in name)


def _graph_file_hash(cfg, name):
    # The real Neo4j-only test suite does not install the text RAG stack.
    from .draft_reference_context import _file_hash
    return _file_hash(cfg,name)


def _graph_load_snapshot(cfg):
    from .kb import load_kb_snapshot
    return load_kb_snapshot(cfg)


def _graph_text_search(query,cfg,**kwargs):
    from .search import search_parent_child
    return search_parent_child(query,cfg,**kwargs)


def _graph_search_documents(documents, sources):
    if sources is None:
        return documents
    if (not isinstance(sources, list) or not 1 <= len(sources) <= 30
            or any(not _graph_safe_source(n) for n in sources)
            or len(set(sources)) != len(sources)
            or not set(sources) <= {d["name"] for d in documents}):
        raise ValueError("Invalid graph reference source selection")
    return [d for d in documents if d["name"] in sources]


def _graph_current_hashes(cfg, documents):
    """Return only originals matching the exact selected revision."""
    return {d["name"]: d["hash"] for d in documents
            if _graph_safe_source(d["name"]) and isinstance(d["hash"], str)
            and re.fullmatch(r"[0-9a-f]{64}", d["hash"])
            and _graph_file_hash(cfg, d["name"]) == d["hash"]}


def _graph_retrieval_rows(tx, config, state, members, terms, phase, sources=None):
    # Count rejected matches separately. Never use expert comments as evidence.
    common = """MATCH (s:MintSnapshot {scope:$scope})-[:HAS_ASSERTION]->(a:MintAssertion {scope:$scope})
WHERE s.id IN $ids AND ($phase='all' OR a.phase=$phase)
AND (a.system IN $members OR a.source IN $members OR a.target IN $members)
AND ($all_sources OR NOT EXISTS {
    MATCH (a)-[:SUPPORTED_BY]->(:MintEvidence)-[:FROM_REVISION]->(d:MintDocumentRevision)
    WHERE NOT d.name IN $sources
})
WITH DISTINCT a
OPTIONAL MATCH (r:MintGraphClaimReview {scope:$scope,selection:$selection,claim:a.id})
WITH a,coalesce(r.status,'pending') AS status,coalesce(r.version,0) AS version
"""
    args = {"scope":config.scope, "ids":state["snapshot_ids"], "selection":state["selection"],
            "members":members, "phase":phase, "all_sources":sources is None, "sources":sources or []}
    counts = tx.run(common + """RETURN count(a) AS total,
sum(CASE WHEN status='rejected' THEN 1 ELSE 0 END) AS rejected""", **args).single(strict=True)
    rows = tx.run(common + """WHERE status IN ['pending','confirmed']
WITH a,status,version,toLower(coalesce(a.name,'')+' '+coalesce(a.description,'')+' '+
coalesce(a.kind,'')+' '+coalesce(a.object,'')+' '+coalesce(a.condition,'')) AS hay
WITH a,status,version,size([t IN $terms WHERE hay CONTAINS t]) AS overlap,
CASE WHEN a.source IN $members AND a.target IN $members THEN 1 ELSE 0 END AS both
RETURN properties(a) AS claim,status,version,overlap,both
ORDER BY both DESC,overlap DESC,status ASC,a.id ASC LIMIT $limit""",
                  **args, terms=terms, limit=MAX_GRAPH_SEARCH_CANDIDATES).data()
    return rows, int(counts["total"] or 0), int(counts["rejected"] or 0)


def _graph_retrieval_proofs(tx, config, claim_ids):
    rows = tx.run("""MATCH (a:MintAssertion {scope:$scope})-[:SUPPORTED_BY]->
(p:MintEvidence {scope:$scope})-[:FROM_REVISION]->(d:MintDocumentRevision {scope:$scope})
WHERE a.id IN $claims
RETURN a.id AS claim_id,p.id AS id,p.quote AS quote,p.parsed_sha256 AS parsed_sha256,
p.role AS role,d.name AS source,d.source_sha256 AS source_sha256
ORDER BY claim_id,id""", scope=config.scope, claims=claim_ids).data()
    proofs = {}
    for row in rows:
        row = dict(row)
        proofs.setdefault(row.pop("claim_id"), []).append(row)
    return proofs


def _graph_claim_rows(candidates, proofs, verified, mapping, names):
    """Never truncate a quote or discard some evidence to make a claim appear valid."""
    rows, stale, invalid, omitted = [], 0, 0, 0
    for candidate in candidates:
        claim = candidate["claim"]
        evidence = proofs.get(claim["id"], [])
        if (not 1 <= len(evidence) <= 8 or any(not isinstance(p["quote"], str) or not p["quote"].strip()
                or len(p["quote"]) > 4000 for p in evidence)):
            invalid += 1
            continue
        if any(p["source"] not in verified or verified[p["source"]] != p["source_sha256"] for p in evidence):
            stale += 1
            continue
        row = {"id":"G"+str(len(rows)+1), "claim_id":claim["id"], "phase":claim["phase"],
               "claim_type":claim["claim_type"], "review":candidate["status"],
               "review_version":candidate.get("version",0), "proofs":evidence,
               "provisional":True}
        if claim["claim_type"] == "connection":
            a, b = mapping[claim["source"]], mapping[claim["target"]]
            row.update(source_id=a,target_id=b,source=names[a],target=names[b],
                       original_source=claim["source"],original_target=claim["target"],
                       kind=claim["kind"],object=claim["object"],condition=claim["condition"])
        else:
            root = mapping[claim["system"]]
            row.update(system_id=root,system=names[root],name=claim["name"],description=claim["description"])
        if len(rows) >= MAX_GRAPH_SEARCH_ROWS or _graph_json_size(rows+[row]) > MAX_GRAPH_SEARCH_BYTES:
            omitted += 1
            continue
        rows.append(row)
    return rows, stale, invalid, omitted


def retrieve_graph_evidence(cfg, config, question, *, expected_generation, focus=None, phase="all", sources=None):
    """One-hop retrieval, independent of the truncated map; exact names/aliases or explicit focus."""
    if (not isinstance(question, str) or not question.strip() or len(question)>MAX_GRAPH_QUERY_CHARS
            or phase not in GRAPH_SEARCH_PHASES or type(expected_generation) is not int
            or expected_generation < 0):
        raise ValueError("Invalid graph search inputs")
    try:
        with db._driver(config) as driver, driver.session(database=config.database) as session:
            with session.begin_transaction(timeout=20) as tx:
                state, plan = view._view_state(tx, config, expected_generation)
                documents = _graph_search_documents(plan["documents"], sources)
                seeds, seeds_limited = _graph_seeds(question, plan["candidates"], focus)
                mapping = {c["id"]:c["resolved_id"] for c in plan["candidates"]}
                names = {c["id"]:c["name_key"] for c in plan["candidates"]}
                members = [k for k,v in mapping.items() if v in seeds]
                terms = list(dict.fromkeys(w for w in _graph_words(question) if len(w)>=3))[:32]
                candidates, total, rejected = [], 0, 0
                proofs = {}
                if members:
                    candidates,total,rejected = _graph_retrieval_rows(tx,config,state,members,terms,phase,sources)
                    proofs = _graph_retrieval_proofs(tx,config,[r["claim"]["id"] for r in candidates])
                tx.commit()
        verified = _graph_current_hashes(cfg, documents)
        rows,stale,invalid,omitted = _graph_claim_rows(candidates,proofs,verified,mapping,names)
        return {"format":"mint-graph-evidence/1","selection":state["selection"],
                "generation":state["generation"],"phase":phase,"seed_ids":seeds,
                "seeds":[names[k] for k in seeds],"rows":rows,"documents":documents,
                "unverified_sources":[d["name"] for d in documents if d["name"] not in verified],
                "diagnostics":{"seeds_limited":seeds_limited,"matched_claims":total,
                               "rejected_claims":rejected,"stale_claims":stale,"invalid_claims":invalid,
                               "candidate_omitted":max(0,total-rejected-len(candidates)),
                               "budget_omitted":omitted},"provisional":True}
    except (db.GraphStoreError, ValueError):
        raise
    except Exception:
        raise db.GraphStoreError("Neo4j evidence retrieval failed") from None


def _graph_expanded_queries(question, evidence, limit):
    """Use only names from returned, revision-matching, non-rejected graph connections."""
    if evidence is None:
        return []
    seeds = set(evidence["seed_ids"])
    names = []
    words = _graph_words(question)
    for row in evidence["rows"]:
        if row["claim_type"] != "connection":
            continue
        for endpoint in ("source", "target"):
            name = row[endpoint]
            if row[endpoint+"_id"] not in seeds and not _graph_contains(words,_graph_words(name)):
                if name not in names and len(question)+3+len(name)<=limit:
                    names.append(name)
    return [question+" — "+name for name in names[:2]]


def _graph_text_retrieval(cfg, question, documents, evidence):
    """Same base text query in text and hybrid modes; expansion has a separate quota."""
    from .draft_reference_context import _verified_sources, _excerpt
    snapshot = _graph_load_snapshot(cfg)
    current = _graph_current_hashes(cfg, documents)
    verified = _verified_sources(cfg, snapshot, list(current))
    verified = {name: h for name,h in verified.items() if current[name] == h}
    limit = min(MAX_GRAPH_QUERY_CHARS, cfg.max_query_chars, cfg.cascade_split_chars)
    if limit<=0 or len(question)>limit:
        raise ValueError("Query exceeds configured search limit")
    queries = [question] + _graph_expanded_queries(question,evidence,limit)
    rows, seen, failures, low, omitted = [], set(), 0, 0, 0
    if verified:
        for i, query in enumerate(queries):
            diagnostics = {}
            items,_ = _graph_text_search(query,cfg,k_neighbors=6,return_items=True,
                                          allow_sources=set(verified),expected_hashes=verified,
                                          snapshot=snapshot,quiet=True,diagnostics=diagnostics)
            if not isinstance(items,list):
                failures+=1
                continue
            low+=int(diagnostics.get("low_conf") is True)
            for pid in dict.fromkeys(pid for item in items for pid in item["ids"]):
                if pid in seen:
                    continue
                row = _excerpt(snapshot,pid,verified)
                quota = MAX_GRAPH_TEXT_BASE_ROWS if i==0 else MAX_GRAPH_TEXT_EXTRA_ROWS
                channel = "baseline" if i==0 else "expansion"
                if row is None:
                    omitted+=1
                    continue
                row.update(id="W"+str(len(rows)+1),channel=channel)
                if (sum(r["channel"]==channel for r in rows)>=quota
                        or _graph_json_size(rows+[row])>MAX_GRAPH_TEXT_BYTES):
                    omitted+=1
                    continue
                seen.add(pid)
                rows.append(row)
    # Recheck originals after search so a concurrent edit cannot silently contribute stale evidence.
    final = _graph_current_hashes(cfg, documents)
    kept = []
    for row in rows:
        if final.get(row["source"])==row["source_sha256"]:
            kept.append({**row,"id":"W"+str(len(kept)+1)})
        else:
            omitted+=1
    return {"rows":kept,"queries":queries if verified else [],
            "unverified_sources":[d["name"] for d in documents
                                  if d["name"] not in verified or final.get(d["name"])!=verified[d["name"]]],
            "failed_queries":failures,"low_confidence_queries":low,"omitted_fragments":omitted}


def retrieve_graph_search(cfg, config, question, *, mode="hybrid", expected_generation,
                          focus=None, phase="all", sources=None):
    """Comparable retrieval-only modes over the identical selected source set.

    Graph claims and indexed text are separate channels, never interchangeable.
    The existing default RAG and generation pipelines are not modified.
    """
    if (mode not in GRAPH_SEARCH_MODES or not isinstance(question,str) or not question.strip()
            or len(question)>MAX_GRAPH_QUERY_CHARS or phase not in GRAPH_SEARCH_PHASES
            or type(expected_generation) is not int or expected_generation<0):
        raise ValueError("Invalid graph search inputs")
    evidence = None
    if mode!="text":
        evidence = retrieve_graph_evidence(cfg,config,question,expected_generation=expected_generation,
                                           focus=focus,phase=phase,**({"sources":sources} if sources is not None else {}))
        documents = evidence["documents"]
        selection = evidence["selection"]
    else:
        current = catalog.read_graph_catalog(config)
        if current["generation"]!=expected_generation:
            raise db.GraphStoreError("Catalog changed; refresh the graph")
        documents,selection = _graph_search_documents(current["documents"], sources),current["selection"]
    text = _graph_text_retrieval(cfg,question,documents,evidence) if mode!="graph" else None
    # Do not reuse an output after a catalog change. Reviews are read at query time.
    latest = catalog.read_graph_catalog(config)
    if latest["generation"]!=expected_generation or latest["selection"]!=selection:
        raise db.GraphStoreError("Catalog changed during search; refresh the graph")
    if evidence is not None:
        final = _graph_current_hashes(cfg,documents)
        kept = []
        for row in evidence["rows"]:
            if all(final.get(p["source"])==p["source_sha256"] for p in row["proofs"]):
                kept.append({**row,"id":"G"+str(len(kept)+1)})
            else:
                evidence["diagnostics"]["stale_claims"]+=1
        evidence["rows"]=kept
        evidence["unverified_sources"]=[d["name"] for d in documents if d["name"] not in final]
    return {"format":"mint-graph-search/1","mode":mode,"question":question,
            "generation":expected_generation,"selection":selection,"focus":focus,"phase":phase,
            "documents":documents,"graph":evidence,"text":text,"provisional":True}
