"""Opt-in full-context drafting baseline. No allocation, RAG or Word writes.

The complete parsed Markdown is sent without filtering. The budget is an
explicit conservative estimate, not a tokenizer or a gateway receipt.
"""
from hashlib import sha256
import json
import math
import re
import time

from .config import FALLBACK_LIMITS
from .document_context import confirm_context, normalize_context
from .draft_atomic import prepare_atomic_sources
from .draft_registry import SOURCE_ROLES
from .draft_section_pilot import pilot_section_options
from .draft_target_analysis import _verify_originals
from .draft_v3_functions import _parse_functions
from .i18n import tr
from .parsing import document_to_markdown
from .prompts import render
from .services import TRUNCATED_MARKERS, ask_llm, capture_usage
from .template_draft import DraftError
from .version import MINT_VERSION


class ContextBudgetError(DraftError):
    """No model request was sent because the input/output budget is unavailable."""


def _digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def prepare_graph_sources(cfg, sources, progress=None):
    """Read the same exact originals for a standalone graph, without Word."""
    sources = list(dict.fromkeys(sources))
    if not sources:
        raise DraftError(tr("Не все основания прочитаны. Генерация полного контекста остановлена."))
    prepared = prepare_atomic_sources(cfg, sources, progress, include_markdown=True)
    if prepared["issues"] or set(prepared["markdown"]) != set(sources):
        raise DraftError(tr("Не все основания прочитаны. Генерация полного контекста остановлена."))
    _verify_originals(cfg, prepared)
    return {**prepared, "source_sections": prepared["sections"], "template": "",
            "template_hash": "", "sections": []}


def prepare_full_context(cfg, sources, template, progress=None):
    """Reuse the original reader and fragment map, but keep exact parsed Markdown."""
    sources = list(dict.fromkeys(sources))
    if not sources or not template:
        raise DraftError(tr("Выберите основания и шаблон Word."))
    prepared = prepare_graph_sources(cfg, sources, progress)
    template_text = document_to_markdown("template.docx", template)
    sections = pilot_section_options(template)
    if not template_text.strip() or not sections:
        raise DraftError(tr("Не удалось определить структуру шаблона."))
    return {"hashes": prepared["hashes"], "revisions": prepared["revisions"],
            "markdown": prepared["markdown"], "spans": prepared["spans"],
            "template": template_text, "template_hash": sha256(template).hexdigest(),
            "sections": sections, "source_sections": prepared["source_sections"], "issues": prepared["issues"]}


def _payload(prepared, roles):
    if set(roles) != set(prepared["markdown"]) or any(
            role not in SOURCE_ROLES for role in roles.values()):
        raise ValueError("Invalid source roles")
    documents = [{"id": f"D{i}", "name": name, "role": roles[name],
                  "markdown": text}
                 for i, (name, text) in enumerate(prepared["markdown"].items(), 1)]
    return {"documents": documents, "template": prepared["template"],
            "sections": prepared["sections"]}


MAX_SYSTEM_PROMPT_CHARS = 32768


def resolve_system_prompt(stage, override=None):
    """An explicit override replaces the default verbatim, never appends to it."""
    if override is None:
        return render(stage)
    if not isinstance(override, str) or not override.strip() or len(override) > MAX_SYSTEM_PROMPT_CHARS:
        raise ValueError("Invalid system prompt")
    return override


def full_context_budget(cfg, stage, payload, output_tokens, *, system_prompt=None,
                        history=None, user_content=None):
    system = resolve_system_prompt(stage, system_prompt)
    content = json.dumps(payload, ensure_ascii=False) if user_content is None else user_content
    previous = [m["content"] for m in (history or [])]
    message_chars = len(system) + len(content) + sum(map(len, previous))
    # One byte per token plus message overhead is deliberately conservative for
    # byte-based tokenizers. The gateway can have its own unknown overhead.
    ratio = float(getattr(cfg, "chars_per_token", 0) or FALLBACK_LIMITS["chars_per_token"])
    if not math.isfinite(ratio) or ratio <= 0:
        raise ValueError("Invalid characters-per-token estimate")
    # Also dominate the shared gateway client\'s character-ratio check, so it
    # cannot silently reduce the requested output reserve on this estimate.
    estimated = max(len(system.encode("utf-8")) + len(content.encode("utf-8"))
                    + sum(len(m.encode("utf-8")) for m in previous),
                    math.ceil(message_chars / ratio)) + 1024 + 32 * len(previous)
    context_limit = int(getattr(cfg, "llm_context_tokens", 0) or 0)
    return {"input_tokens_estimate": estimated, "context_limit": context_limit,
            "context_known": bool(getattr(cfg, "llm_context_known", False)),
            "output_tokens_reserved": output_tokens, "source_count": len(payload["documents"]),
            "source_chars": sum(len(d["markdown"]) for d in payload["documents"]),
            "template_chars": len(payload["template"]), "system_chars": len(system),
            "user_chars": len(content) + sum(map(len, previous))}


def _call(cfg, stage, payload, output_tokens, *, diagnostic=None, trace=None, system_prompt=None,
          history=None, user_content=None):
    system = resolve_system_prompt(stage, system_prompt)
    content = json.dumps(payload, ensure_ascii=False) if user_content is None else user_content
    budget = full_context_budget(cfg, stage, payload, output_tokens, system_prompt=system,
                                 history=history, user_content=content)
    if diagnostic is not None:
        diagnostic.update(budget, request_sent=False, response_chars=0, application_calls=0)
    estimated, context_limit = budget["input_tokens_estimate"], budget["context_limit"]
    if not budget["context_known"] or context_limit <= 0:
        raise ContextBudgetError(tr("Для полного контекста укажите известный размер окна модели."))
    if output_tokens <= 0 or estimated + output_tokens > context_limit:
        raise ContextBudgetError(tr("Полный контекст с резервом ответа не помещается в окно модели. Запрос не отправлен."))
    if trace is not None:
        trace.append({"stage": stage, "model": str(cfg.llm_model), "temperature": 0,
                      "max_tokens": output_tokens, "system": system, "user": content,
                      **({"history": history} if history is not None else {})})
    started = time.perf_counter()
    if diagnostic is not None:
        diagnostic.update(request_sent=True, application_calls=1)
    try:
        with capture_usage() as usage:
            answer = ask_llm(system, content, cfg, temperature=0, max_tokens=output_tokens,
                             **({"history": history} if history is not None else {}))
    finally:
        elapsed = round(time.perf_counter() - started, 3)
        if diagnostic is not None:
            diagnostic["seconds"] = elapsed
            diagnostic.update(usage)
    if diagnostic is not None:
        diagnostic.update(response_chars=len(answer) if isinstance(answer, str) else 0,
                          response_truncated=isinstance(answer, str) and any(m in answer for m in TRUNCATED_MARKERS))
    if usage.get("finish_reason") == "length":
        raise DraftError(tr("Шлюз сообщил об обрыве по лимиту ответа ({n} токенов запрошено). Увеличьте лимит этапа или сократите объём задания.", n=output_tokens))
    if stage in ("draft_full_context_edit", "draft_document_dialog"):
        # Gateway errors may include raw response bodies. Only show safe categories.
        if not isinstance(answer, str) or not answer.strip() or answer.startswith(("❌ [ПУСТОЙ ОТВЕТ]", "❌ [EMPTY ANSWER]")):
            raise DraftError(tr("Модель вернула пустой ответ."))
        if answer.startswith(("❌ [ТАЙМАУТ MINT]", "❌ [MINT TIMEOUT]")):
            raise DraftError(tr("Модель не ответила за {n} с.", n=cfg.llm_timeout))
        if answer.startswith(("❌ [ОТВЕТ ОБРЕЗАН]", "❌ [ANSWER TRUNCATED]")) or any(m in answer for m in TRUNCATED_MARKERS):
            raise DraftError(tr("Ответ оборвался. Сократите запрос или проверьте лимит ответа чата."))
        if answer.lstrip().startswith("❌"):
            raise DraftError(tr("Не удалось получить ответ от сервиса модели."))
    if (not isinstance(answer, str) or not answer.strip() or answer.lstrip().startswith("❌")
            or any(marker in answer for marker in TRUNCATED_MARKERS)):
        raise DraftError(tr("Модель не вернула полный ответ. Проверьте шлюз и лимит ответа."))
    return answer, {**usage, "application_calls": 1, "seconds": elapsed,
                    "source_count": len(payload["documents"]),
                    "source_chars": sum(len(d["markdown"]) for d in payload["documents"]),
                    "template_chars": len(payload["template"]),
                    "system_chars": len(system), "user_chars": budget["user_chars"],
                    "input_tokens_estimate": estimated, "estimate_method": "max_utf8_bytes_or_configured_ratio_plus_1024",
                    "context_limit": context_limit, "output_tokens_reserved": output_tokens,
                    "system_sha256": _digest(system), "user_sha256": _digest(content),
                    "response_chars": len(answer)}


def _signature(prepared, roles):
    return _digest(json.dumps({"hashes": prepared["hashes"], "revisions": prepared["revisions"],
                               "template": prepared["template_hash"], "roles": roles},
                              sort_keys=True, ensure_ascii=False))


def propose_full_context(cfg, prepared, roles, current=None, *, trace=None, system_prompt=None):
    """Propose context and a single function catalogue from unfiltered documents."""
    _verify_originals(cfg, prepared)
    payload = _payload(prepared, roles)
    current = normalize_context(current or {})
    payload["current"] = current
    answer, diagnostics = _call(cfg, "draft_full_context_discover", payload,
                                int(cfg.max_tokens), **({"trace": trace} if trace is not None else {}),
                                **({"system_prompt": system_prompt} if system_prompt is not None else {}))
    try:
        raw = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", answer.strip(), flags=re.I))
        proposed = normalize_context(raw["context"])
        parsed, rejected = _parse_functions(raw, {d["id"] for d in payload["documents"]})
    except (ValueError, TypeError, KeyError) as exc:
        raise DraftError(tr("Не удалось прочитать перечень функций.")) from exc
    if rejected:
        raise DraftError(tr("Не удалось прочитать перечень функций."))
    context = {k: current[k] or proposed[k] for k in current}
    _verify_originals(cfg, prepared)
    return {"signature": _signature(prepared, roles), "context": context,
            "functions": {f"C{i}": row for i, row in enumerate(parsed, 1)},
            "diagnostics": diagnostics, "requires_expert_review": True}


def generate_full_context(cfg, prepared, roles, catalogue, context, selected, sections, *, general=False,
                          project_graph=None, graph_focus=None, reference_context=None, neo4j_context=None, trace=None,
                          system_prompt=None):
    """Generate a Markdown draft for explicitly selected sections, not a Word edit."""
    _verify_originals(cfg, prepared)
    context = confirm_context(context)
    if catalogue["signature"] != _signature(prepared, roles) or catalogue["context"] != context:
        raise DraftError(tr("Контекст или основания изменились. Повторите определение функций."))
    functions = catalogue["functions"]
    selected = list(dict.fromkeys(selected))
    sections = list(dict.fromkeys(sections))
    section_map = {r["index"]: r["title"] for r in prepared["sections"]}
    if (not sections or any(s not in section_map for s in sections)
            or any(f not in functions for f in selected) or not (selected or general)):
        raise ValueError("Invalid confirmed scope")
    payload = _payload(prepared, roles)
    payload.update(context=context, functions=[{"id": f, **functions[f]} for f in selected],
                   all_functions=[{"id": f, **row} for f, row in functions.items()],
                   general=bool(general),
                   selected_sections=[{"index": i, "title": section_map[i]} for i in sections])
    if neo4j_context is not None and (reference_context is not None or project_graph is not None):
        raise ValueError("Select one experimental reference context")
    graph_meta = None
    if project_graph is not None:
        from .project_graph_store import graph_context
        extra = graph_context(cfg, prepared, roles, project_graph, graph_focus)
        payload["project_graph_context"] = extra
        graph_meta = {"signature": project_graph["signature"], "focus": graph_focus,
                      "context_sha256": _digest(json.dumps(extra, ensure_ascii=False, sort_keys=True)),
                      "edges": len(extra["edges"]), "omitted_edges": extra["omitted_edges"]}
    elif graph_focus is not None:
        raise ValueError("Graph focus without graph")
    references = None
    if reference_context is not None:
        from .draft_reference_context import validate_reference_context
        references = validate_reference_context(cfg, prepared, reference_context, target=context["target"],
                                                functions=[functions[f]["name"] for f in selected])
        payload["reference_context"] = references
    neo4j = None
    if neo4j_context is not None:
        from .draft_graph_context import validate_draft_graph_context, draft_graph_wire
        neo4j = validate_draft_graph_context(cfg, prepared, neo4j_context, target=context["target"],
                                            functions=[functions[f]["name"] for f in selected])
        payload["neo4j_context"] = draft_graph_wire(neo4j)
    answer, diagnostics = _call(cfg, "draft_full_context_generate", payload, int(cfg.max_tokens),
                                **({"trace": trace} if trace is not None else {}),
                                **({"system_prompt": system_prompt} if system_prompt is not None else {}))
    if neo4j is not None:
        validate_draft_graph_context(cfg, prepared, neo4j)
        diagnostics.update(reference_mode=neo4j["mode"], graph_rows=len(neo4j["graph_rows"]),
                           text_rows=len(neo4j["text_rows"]), reference_seconds=neo4j["diagnostics"]["seconds"],
                           reference_context_sha256=_digest(json.dumps(payload["neo4j_context"],
                                                                       ensure_ascii=False, sort_keys=True)))
    if neo4j is None:
        diagnostics["reference_mode"] = "legacy" if references is not None or graph_meta is not None else "base"
    if references is not None:
        validate_reference_context(cfg, prepared, references)
    _verify_originals(cfg, prepared)
    return {"format": "mint-full-context/1", "mint": MINT_VERSION,
            "model": str(cfg.llm_model), "context": context, "roles": dict(roles),
            "source_hashes": dict(prepared["hashes"]), "parsed_hashes": dict(prepared["revisions"]),
            "template_hash": prepared["template_hash"], "selected": selected,
            "functions": payload["functions"], "selected_sections": payload["selected_sections"],
            "general": bool(general), "markdown": answer, "diagnostics": diagnostics,
            "discovery_diagnostics": catalogue["diagnostics"],
            **({"graph_context": graph_meta} if graph_meta is not None else {}),
            **({"reference_context": references} if references is not None else {}),
            **({"neo4j_context": neo4j} if neo4j is not None else {}),
            "requires_expert_review": True}
