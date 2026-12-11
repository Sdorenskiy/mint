"""Explicit, revision-bound graph/RAG reference context for full-context drafting.

The complete project bases are never filtered. The same selected reference
sources and baseline queries are used for text and hybrid experiments.
No retrieval is repeated when validating a saved packet.
"""
import json
import re
import time
from hashlib import sha256

from . import graph_retrieval as g
from . import graph_catalog as catalog
from . import graph_view as view
from . import neo4j_graph_store as db

DRAFT_GRAPH_MODES = ("text", "hybrid")
MAX_DRAFT_GRAPH_QUERIES = 4
MAX_DRAFT_GRAPH_BYTES = 48 * 1024  # per channel
MAX_DRAFT_GRAPH_ROWS = 16
MAX_DRAFT_TEXT_ROWS = 18


def _draft_graph_digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             allow_nan=False).encode("utf-8")).hexdigest()


def draft_graph_signature(prepared, target, functions, sources, mode, focus):
    return _draft_graph_digest({"bases":prepared["hashes"],"parsed":prepared["revisions"],
                               "target":target,"functions":functions,"sources":sources,
                               "mode":mode,"focus":focus})


def draft_graph_database_id(config):
    return _draft_graph_digest([config.uri,config.user,config.database,config.scope])


def _draft_graph_inputs(prepared,target,functions,sources,mode,focus):
    if (not isinstance(target,str) or not target.strip() or len(target)>180
            or not isinstance(functions,list) or len(functions)>200
            or any(not isinstance(f,str) or not f.strip() or len(f)>1000 for f in functions)
            or not isinstance(sources,list) or not 1<=len(sources)<=30
            or any(not g._graph_safe_source(n) or n in prepared["hashes"] for n in sources)
            or len(set(sources))!=len(sources) or mode not in DRAFT_GRAPH_MODES
            or (focus is not None and (mode!="hybrid" or not isinstance(focus,str)
                                       or not re.fullmatch(r"[0-9a-f]{64}",focus)))):
        raise ValueError("Invalid draft graph scope")


def _draft_graph_queries(cfg,target,functions):
    limit=min(g.MAX_GRAPH_QUERY_CHARS,cfg.max_query_chars,cfg.cascade_split_chars)
    if len(target)>limit or limit<=0:
        raise ValueError("Target exceeds configured query limit")
    candidates=list(dict.fromkeys([target]+[target+" — "+f for f in functions]))
    valid=[q for q in candidates if len(q)<=limit]
    queries=valid[:MAX_DRAFT_GRAPH_QUERIES]
    return queries,len(candidates)-len(queries)


def _draft_graph_merge(results, identity, prefix, limit, *, text=False):
    rows,seen,omitted=[],set(),0
    lists=[r for r in results]
    if text:
        # All original-query rows precede expansions so the latter never
        # displace the common baseline in a fair A/B/C comparison.
        lists=[[row for row in r if row["channel"]==channel]
               for channel in ("baseline","expansion") for r in results]
        boundary=len(results)
    else:
        boundary=len(lists)
    for group in (lists[:boundary],lists[boundary:]):
        for i in range(max(map(len,group),default=0)):
            for rows_i in group:
                if i>=len(rows_i):
                    continue
                row=rows_i[i]
                key=row[identity]
                if key in seen:
                    continue
                seen.add(key)
                proposed={**row,"id":prefix+str(len(rows)+1)}
                if len(rows)>=limit or g._graph_json_size(rows+[proposed])>MAX_DRAFT_GRAPH_BYTES:
                    omitted+=1
                    continue
                rows.append(proposed)
    return rows,omitted


def retrieve_draft_graph_context(cfg,prepared,target,functions,sources,mode,*,focus=None,
                                 expected_generation,config=None):
    _draft_graph_inputs(prepared,target,functions,sources,mode,focus)
    config=config if config is not None else db.settings()
    queries,omitted_queries=_draft_graph_queries(cfg,target,functions)
    started=time.perf_counter()
    current=catalog.read_graph_catalog(config)
    if current["generation"]!=expected_generation or not current["selection"]:
        raise db.GraphStoreError("Catalog changed; refresh before retrieving draft context")
    documents=g._graph_search_documents(current["documents"],sources)
    # A common explicit reference set, even in text mode. Do not search all Wiki.
    results=[]
    for query in queries:
        results.append(g.retrieve_graph_search(cfg,config,query,mode=mode,
                       expected_generation=expected_generation,focus=focus,
                       phase="all",sources=sources))
    graphs=[r["graph"] for r in results if r["graph"] is not None]
    texts=[r["text"] for r in results]
    graph_rows,go=_draft_graph_merge([r["rows"] for r in graphs],"claim_id","G",MAX_DRAFT_GRAPH_ROWS)
    text_rows,wo=_draft_graph_merge([r["rows"] for r in texts],"parent_id","W",MAX_DRAFT_TEXT_ROWS,text=True)
    packet={"format":"mint-draft-graph-context/1","mode":mode,"target":target,
            "functions":list(functions),"sources":list(sources),"focus":focus,
            "signature":draft_graph_signature(prepared,target,functions,sources,mode,focus),
            "database_id":draft_graph_database_id(config),"selection":current["selection"],
            "generation":expected_generation,"documents":documents,"queries":queries,
            "graph_rows":graph_rows,"text_rows":text_rows,
            "diagnostics":{"omitted_queries":omitted_queries,
                           "graph_matched":sum(r["diagnostics"]["matched_claims"] for r in graphs),
                           "graph_rejected":sum(r["diagnostics"]["rejected_claims"] for r in graphs),
                           "graph_stale":sum(r["diagnostics"]["stale_claims"] for r in graphs),
                           "graph_invalid":sum(r["diagnostics"]["invalid_claims"] for r in graphs),
                           "graph_omitted":go+sum(r["diagnostics"]["candidate_omitted"]+
                                                  r["diagnostics"]["budget_omitted"] for r in graphs),
                           "seeds_limited":any(r["diagnostics"]["seeds_limited"] for r in graphs),
                           "text_failed":sum(r["failed_queries"] for r in texts),
                           "text_low_confidence":sum(r["low_confidence_queries"] for r in texts),
                           "text_omitted":wo+sum(r["omitted_fragments"] for r in texts),
                           "text_queries":sum(len(r["queries"]) for r in texts),
                           "unverified_graph_sources":sorted({n for r in graphs for n in r["unverified_sources"]}),
                           "unverified_text_sources":sorted({n for r in texts for n in r["unverified_sources"]}),
                           "seconds":round(time.perf_counter()-started,3)},
            "provisional":True}
    return validate_draft_graph_context(cfg,prepared,packet,config=config)


def _draft_graph_validate_claims(cfg,config,pack,documents):
    """Reconstruct requested claims from the current selected DB, not imported JSON."""
    rows=pack["graph_rows"]
    with db._driver(config) as driver, driver.session(database=config.database) as session:
        with session.begin_transaction(timeout=20) as tx:
            state,plan=view._view_state(tx,config,pack["generation"])
            if (state["selection"]!=pack["selection"] or
                    g._graph_search_documents(plan["documents"],pack["sources"])!=documents):
                raise ValueError("Graph catalog selection changed")
            # Check focus even if there were no graph claims.
            mapping={c["id"]:c["resolved_id"] for c in plan["candidates"]}
            names={c["id"]:c["name_key"] for c in plan["candidates"]}
            if pack["focus"] is not None and pack["focus"] not in set(mapping.values()):
                raise ValueError("Graph focus changed")
            # Text-only mode never reads graph assertions or proofs.
            ids=[row["claim_id"] for row in rows]
            candidates=[]
            if ids:
                candidates=tx.run("""MATCH (s:MintSnapshot {scope:$scope})-[:HAS_ASSERTION]->(a:MintAssertion {scope:$scope})
WHERE s.id IN $snapshots AND a.id IN $claims
WITH DISTINCT a
OPTIONAL MATCH (r:MintGraphClaimReview {scope:$scope,selection:$selection,claim:a.id})
RETURN properties(a) AS claim,coalesce(r.status,'pending') AS status,coalesce(r.version,0) AS version""",
                                  scope=config.scope,snapshots=state["snapshot_ids"],claims=ids,
                                  selection=state["selection"]).data()
            proofs=g._graph_retrieval_proofs(tx,config,ids) if ids else {}
            tx.commit()
    by_id={r["claim"]["id"]:r for r in candidates}
    if set(by_id)!=set(ids) or any(r["status"] not in ("pending","confirmed") for r in candidates):
        raise ValueError("Graph claims changed or were rejected")
    if ids:
        # Recheck that every claim is incident to an allowed search seed and
        # all its evidence belongs to the approved reference sources.
        seeds=set()
        for query in pack["queries"]:
            seeds.update(g._graph_seeds(query,plan["candidates"],pack["focus"])[0])
        for cid in ids:
            claim=by_id[cid]["claim"]
            endpoints=[claim[k] for k in ("system","source","target") if k in claim]
            if not any(mapping.get(k) in seeds for k in endpoints):
                raise ValueError("Graph claim outside search focus")
        verified=g._graph_current_hashes(cfg,documents)
        canonical,stale,invalid,omitted=g._graph_claim_rows([by_id[cid] for cid in ids],proofs,verified,mapping,names)
        if stale or invalid or omitted or canonical!=rows:
            raise ValueError("Graph proof or review changed")
    return rows


def validate_draft_graph_context(cfg,prepared,pack,*,target=None,functions=None,config=None):
    """Fail closed on changed source scope, selected claims, reviews or text index.

    No model, embedding or reranking calls. Does not assert retrieval completeness
    or authenticate the authorship of an imported draft.
    """
    if not isinstance(pack,dict) or pack.get("format")!="mint-draft-graph-context/1":
        raise ValueError("Invalid draft graph context")
    expected_keys={"format","mode","target","functions","sources","focus","signature",
                   "database_id","selection","generation","documents","queries","graph_rows",
                   "text_rows","diagnostics","provisional"}
    if set(pack)!=expected_keys or pack["provisional"] is not True:
        raise ValueError("Invalid graph context schema")
    t,fs,sources,mode,focus=(pack[k] for k in ("target","functions","sources","mode","focus"))
    _draft_graph_inputs(prepared,t,fs,sources,mode,focus)
    if ((target is not None and t!=target) or (functions is not None and fs!=functions)
            or pack["signature"]!=draft_graph_signature(prepared,t,fs,sources,mode,focus)):
        raise ValueError("Draft graph scope changed")
    config=config if config is not None else db.settings()
    if (pack["database_id"]!=draft_graph_database_id(config) or
            type(pack["generation"]) is not int or pack["generation"]<1 or
            not isinstance(pack["selection"],str) or not re.fullmatch(r"[0-9a-f]{64}",pack["selection"])):
        raise ValueError("Graph database or generation changed")
    queries,omitted_queries=_draft_graph_queries(cfg,t,fs)
    if pack["queries"]!=queries:
        raise ValueError("Graph search queries changed")
    current=catalog.read_graph_catalog(config)
    documents=g._graph_search_documents(current["documents"],sources)
    if (current["generation"]!=pack["generation"] or current["selection"]!=pack["selection"]
            or documents!=pack["documents"]):
        raise ValueError("Graph catalog or source revisions changed")
    for key,identity,prefix,limit in (("graph_rows","claim_id","G",MAX_DRAFT_GRAPH_ROWS),
                                      ("text_rows","parent_id","W",MAX_DRAFT_TEXT_ROWS)):
        rows=pack[key]
        if (not isinstance(rows,list) or len(rows)>limit or g._graph_json_size(rows)>MAX_DRAFT_GRAPH_BYTES
                or any(not isinstance(r,dict) or not isinstance(r.get(identity),str)
                       or r.get("id")!=prefix+str(i) for i,r in enumerate(rows,1))
                or len({r[identity] for r in rows})!=len(rows)):
            raise ValueError("Invalid graph context rows")
    if mode=="text" and pack["graph_rows"]:
        raise ValueError("Graph evidence in text-only mode")
    if mode=="hybrid":
        _draft_graph_validate_claims(cfg,config,pack,documents)
    if not (pack["graph_rows"] or pack["text_rows"]):
        raise ValueError("No revision-matching graph or text evidence")
    snapshot=g._graph_load_snapshot(cfg) if pack["text_rows"] else None
    verified={}
    if snapshot is not None:
        from .draft_reference_context import _verified_sources
        verified=_verified_sources(cfg,snapshot,list(sources))
    selected_hashes={d["name"]:d["hash"] for d in documents}
    verified={n:h for n,h in verified.items() if selected_hashes.get(n)==h}
    if pack["text_rows"]:
        from .draft_reference_context import _excerpt
    for row in pack["text_rows"]:
        canonical=_excerpt(snapshot,row["parent_id"],verified) if snapshot is not None else None
        if (canonical is None or row.get("channel") not in ("baseline","expansion")
                or (mode=="text" and row["channel"]!="baseline")
                or {**canonical,"id":row["id"],"channel":row["channel"]}!=row):
            raise ValueError("Graph text evidence or index changed")
    diagnostics=pack["diagnostics"]
    counters={"omitted_queries","graph_matched","graph_rejected","graph_stale","graph_invalid",
              "graph_omitted","text_failed","text_low_confidence","text_omitted","text_queries"}
    if (not isinstance(diagnostics,dict) or set(diagnostics)!=counters|
            {"seeds_limited","unverified_graph_sources","unverified_text_sources","seconds"}
            or any(type(diagnostics[k]) is not int or not 0<=diagnostics[k]<=1000000 for k in counters)
            or diagnostics["omitted_queries"]!=omitted_queries
            or type(diagnostics["seeds_limited"]) is not bool
            or type(diagnostics["seconds"]) not in (int,float) or not 0<=diagnostics["seconds"]<=86400):
        raise ValueError("Invalid graph context diagnostics")
    for k in ("unverified_graph_sources","unverified_text_sources"):
        values=diagnostics[k]
        if (not isinstance(values,list) or any(not isinstance(n,str) or n not in sources for n in values)
                or len(set(values))!=len(values)):
            raise ValueError("Invalid graph source diagnostics")
    latest=catalog.read_graph_catalog(config)
    if latest["generation"]!=pack["generation"] or latest["selection"]!=pack["selection"]:
        raise ValueError("Graph catalog changed during validation")
    return pack


def draft_graph_wire(pack):
    """Only validated evidence and minimal routing metadata go to the model."""
    return {"mode":pack["mode"],"graph_rows":pack["graph_rows"],"text_rows":pack["text_rows"],
            "provisional":True}


def draft_wiki_rows(snapshot):
    """Indexed text references only; never use a model graph assertion as AS IS proof."""
    if "neo4j_context" in snapshot:
        return snapshot["neo4j_context"]["text_rows"]
    return snapshot.get("reference_context",{}).get("rows",[])
