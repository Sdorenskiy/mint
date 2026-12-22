"""Оформление интерфейса: стили, шапка, штамп заключения, счётчики и список источников.

Всё своё — шрифты из ./static (server.enableStaticServing в .streamlit/config.toml), ничего не грузится из
интернета, поэтому работает в закрытом контуре. Стили — mint/ui/assets/mint.css.
"""

import html
import re
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import streamlit as st

from ..audit import _SEVERITIES
from ..i18n import N_, get_lang, tr
from ..text import short_path

_CSS = Path(__file__).with_name("assets") / "mint.css"


@lru_cache(maxsize=1)
def _css():
    return _CSS.read_text(encoding="utf-8")


def inject_theme():
    """Стили страницы. Якорь нужен, чтобы контейнер со стилями не занимал места (см. mint.css)."""
    theme = getattr(getattr(st, "context", None), "theme", None)
    mode = "dark" if getattr(theme, "type", None) == "dark" else "light"
    st.markdown(f"<style>{_css()}</style><span id=\"mint-theme-anchor\" data-mode=\"{mode}\"></span>", unsafe_allow_html=True)


_LEAF = ('<svg class="mint-mark" viewBox="0 0 48 48" aria-hidden="true">'
         '<path class="mint-mark__leaf" d="M7 41 C 7 19, 21 7, 41 7 C 41 27, 29 41, 7 41 Z"/>'
         '<path class="mint-mark__vein" d="M7 41 C 17 31, 25 23, 33 15"/></svg>')


def header_html():
    return (f'<header class="mint-hero">{_LEAF}<div class="mint-hero__text">'
            '<div class="mint-wordmark" role="heading" aria-level="1"><span class="mint-wordmark__ink">MINT</span></div>'
            f'<p class="mint-hero__lede">{html.escape(tr("Интеллектуальная RAG-система: ответы по базе знаний, аудит документов и контроль исправлений — со ссылками на источники"))}</p>'
            '</div></header>')


def render_header():
    st.markdown(header_html(), unsafe_allow_html=True)


def empty_chat_html(docs, shown=6):
    """Пустой чат: что лежит в базе и чего ждать от ответа."""
    if not docs:
        text = tr("База знаний пока пуста. Добавьте документы в разделе «База знаний» («Добавить регламенты в базу») — "
                  "и задавайте вопросы: ответ придёт со ссылками на разделы.")
        return f'<div class="mint-empty"><p>{html.escape(text)}</p></div>'
    text = tr("Документов в базе: {n}. Задайте вопрос — ответ придёт со ссылками на разделы, из которых он взят.",
              n=len(docs))
    chips = "".join(f'<li style="--i:{i}">{html.escape(d)}</li>' for i, d in enumerate(docs[:shown]))
    if len(docs) > shown:
        chips += f'<li class="is-more" style="--i:{shown}">{html.escape(tr("и ещё {n}", n=len(docs) - shown))}</li>'
    return f'<div class="mint-empty"><p>{html.escape(text)}</p><ul class="mint-empty__docs">{chips}</ul></div>'


def _fold(s):
    """Название для поиска: без регистра, «ё» = «е», «_», «-», «.» и пробелы — один пробел."""
    return re.sub(r"[\s_.\-]+", " ", (s or "").lower().replace("ё", "е")).strip()


def doc_matches(name, query):
    """Подходит ли документ к строке поиска: все слова запроса есть в названии («записка ч1» ↔
    «Пояснительная_записка_ч1.docx»). Пустой запрос — подходит любой."""
    name = _fold(name)
    return all(w in name for w in _fold(query).split())


def _short_date(stamp):
    """«2026-10-20 14:33:10» → «20.10.2026» (по-английски — «2026-10-20»)."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", stamp or "")
    if not m:
        return ""
    y, mo, d = m.groups()
    return f"{y}-{mo}-{d}" if get_lang() == "en" else f"{d}.{mo}.{y}"


def _breakable(name):
    """Длинное имя файла переносится по «_» и «-», а не посреди слова."""
    return re.sub(r"([_\-])", r"\1<wbr>", html.escape(name))


def kb_docs_html(rows, roles=None):
    """Документы базы (kb.kb_document_status) компактным списком: значок роли, название, векторы и дата; ошибка
    (другая модель эмбеддингов) — коротко под названием, подробности и примечания — подсказкой при наведении.
    Список прокручивается внутри себя (mint.css)."""
    roles = roles or {}
    cards, always = set(roles.get("cards") or ()), set(roles.get("always") or ())
    items = []
    for r in rows:
        errors = [t for lvl, t in r["issues"] if lvl == "error"]
        notes = [t for lvl, t in r["issues"] if lvl != "error"]
        if r["name"] in cards:
            icon, role = "🗂️", tr("карточка системы")
        elif r["name"] in always:
            icon, role = "📌", tr("правила экспертов: учитываются в каждом аудите")
        else:
            icon, role = "📄", ""
        meta = [tr("векторов: {n}", n=f"{int(r.get('vectors') or 0):,}".replace(",", "\u00a0"))]
        date = _short_date(r.get("indexed_at"))
        if date:
            meta.append(date)
        note = (f' <span class="mint-kbdocs__note" title="{html.escape(" ".join(notes))}">ℹ️</span>' if notes else "")
        flag = (f'<span class="mint-kbdocs__flag" title="{html.escape(" ".join(errors))}">⛔ '
                f'{html.escape(tr("другая модель эмбеддингов — переиндексируйте"))}</span>' if errors else "")
        title = f' title="{html.escape(role)}"' if role else ""
        items.append(f'<li class="{"is-error" if errors else ""}"><span class="mint-kbdocs__icon"{title}>{icon}</span>'
                     f'<span class="mint-kbdocs__name">{_breakable(r["name"])}</span>'
                     f'<span class="mint-kbdocs__meta">{html.escape(" · ".join(meta))}{note}</span>{flag}</li>')
    return f'<ul class="mint-kbdocs" aria-label="{html.escape(tr("Документы в базе"))}">{"".join(items)}</ul>'


CONSULT_EXAMPLES = (
    N_("Разбери проблему: при росте нагрузки растёт очередь входящих сообщений и задержка обработки. Что можно сделать?"),
    N_("Нарисуй схему прохождения входящего сообщения: от приёма до сохранения в архиве."),
    N_("Объясни, из каких компонентов состоит система и как они взаимодействуют."),
)


def consult_empty_html(n_docs):
    """Пустой разговор с консультантом: что он умеет, как читать ответ, примеры запросов."""
    lead = tr("Опишите проблему, попросите схему или объяснение. Консультант прочитает в базе, как устроены ваши "
              "системы, и сам предложит решения: 📄 — из документов, со ссылками; 💡 — предложения и знания модели; "
              "❔ — утверждение о ваших системах без ссылки, проверьте его. Нужен точный ответ «что написано в "
              "документе» — вкладка «Чат».")
    if not n_docs:
        lead += " " + tr("База знаний пока пуста: ответы будут без опоры на ваши документы.")
    chips = "".join(f'<li style="--i:{i}">{html.escape(tr(e))}</li>' for i, e in enumerate(CONSULT_EXAMPLES))
    return (f'<div class="mint-empty"><p>{html.escape(lead)}</p>'
            f'<ul class="mint-empty__docs mint-empty__examples">{chips}</ul></div>')


def consult_found_html(msg):
    """«Что нашёл в вики»: поисковые запросы по сторонам вопроса и что получила модель."""
    asp = []
    for i, a in enumerate(msg.get("aspects") or []):
        meta = (tr("ничего не найдено") if not a.get("found") else tr("найдено: {n}", n=len(a["found"]))
                + (" · " + tr("уверенность низкая") if a.get("low_conf") else ""))
        asp.append(f'<li style="--i:{i}"><span class="mint-src__n">{i + 1}</span>'
                   f'<span class="mint-src__doc">{html.escape(a.get("query") or "")}</span>'
                   f'<span class="mint-src__meta">{html.escape(meta)}</span></li>')
    got = []
    for i, b in enumerate(msg.get("blocks") or []):
        icon = "🗂️" if b.get("kind") == "card" else "📄"
        what = (tr("карточка системы") if b.get("kind") == "card"
                else tr("раздел целиком") if b.get("expanded") else tr("найденный фрагмент"))
        meta = f"{what} · " + tr("{n} симв.", n=f"{int(b.get('chars') or 0):,}".replace(",", " "))
        path = short_path(b.get("path") or "") if b.get("path") else ""
        doc = html.escape(f"{icon} {b.get('source') or ''}") + (f" <span>› {html.escape(path)}</span>" if path else "")
        got.append(f'<li style="--i:{i}"><span class="mint-src__n">{i + 1}</span>'
                   f'<span class="mint-src__doc">{doc}</span><span class="mint-src__meta">{html.escape(meta)}</span></li>')
    out = f'<p class="mint-found__h">{html.escape(tr("Поиск по сторонам вопроса"))}</p><ol class="mint-sources">{"".join(asp)}</ol>'
    if got:
        out += (f'<p class="mint-found__h">{html.escape(tr("Что получила модель"))}</p>'
                f'<ol class="mint-sources">{"".join(got)}</ol>')
    else:
        out += f'<p class="mint-found__h">{html.escape(tr("В базе по запросу ничего не нашлось."))}</p>'
    return out


def tally_html(items):
    """[(css-класс, подпись, число)] → счётчики; число дублируется скрыто для экранных дикторов."""
    cells = []
    for cls, label, n in items:
        cls = f"{cls} is-zero" if not n else cls
        cells.append(f'<div class="{cls}"><dt>{html.escape(label)}</dt>'
                     f'<dd><span class="mint-count" style="--mint-n:{int(n)}" aria-hidden="true"></span>'
                     f'<span class="mint-sr">{int(n)}</span></dd></div>')
    return f'<dl class="mint-tally">{"".join(cells)}</dl>'


def audit_verdict(findings, n_failed=0):
    """Вердикт аудита по замечаниям: (вид, надпись на штампе, {критичность: число})."""
    counts = {sev: 0 for sev in _SEVERITIES}
    for f in findings or []:
        if f.get("severity") in counts:
            counts[f["severity"]] += 1
    critical, medium, low = (counts[s] for s in _SEVERITIES)
    if critical:
        kind, label = "rework", tr("Требует доработки")
    elif medium or low:
        kind, label = "remarks", tr("Есть замечания")
    elif n_failed:
        kind, label = "incomplete", tr("Проверено не полностью")
    else:
        kind, label = "approved", tr("Замечаний не найдено")
    return kind, label, counts


def audit_verdict_html(findings, n_failed=0, n_sections=0):
    kind, label, counts = audit_verdict(findings, n_failed)
    critical, medium, low = (counts[s] for s in _SEVERITIES)
    note = ""
    if n_failed:
        note = tr("Не выполнено проверок: {n_failed} из {n_sections} — результат нельзя считать согласованием.",
                  n_failed=n_failed, n_sections=n_sections)
    if n_failed and not n_sections:
        note = tr("Полнота проверки не подтверждена.")
    tally = tally_html([("is-critical", tr("критичные"), critical), ("is-medium", tr("средние"), medium),
                    ("is-low", tr("низкие"), low)])
    return (f'<section class="mint-verdict mint-verdict--{kind}" aria-label="{html.escape(label)}">'
            f'<div class="mint-stamp">{html.escape(label)}</div>{tally}'
            + (f'<p class="mint-verdict__note">{html.escape(note)}</p>' if note else "") + "</section>")


def review_tally(rows):
    """Счётчики контроля исправлений по первому символу статуса (✅ ⚠️ ❌ ❓ — одинаковы во всех языках)."""
    keys = {"✅": "fixed", "⚠": "partial", "❌": "not_fixed", "❓": "unverified"}
    counts = dict.fromkeys(keys.values(), 0)
    for row in rows or []:
        key = keys.get((row.get("status") or " ")[0])
        if key:
            counts[key] += 1
    return counts


def review_tally_html(rows):
    c = review_tally(rows)
    if c["not_fixed"]:
        kind, label = "rework", tr("Есть неисправленные")
    elif c["partial"] or c["unverified"]:
        kind, label = "remarks", tr("Исправлено не всё")
    else:
        kind, label = "approved", tr("Всё исправлено")
    tally = tally_html([("is-ok", tr("исправлено"), c["fixed"]), ("is-medium", tr("частично"), c["partial"]),
                    ("is-critical", tr("не исправлено"), c["not_fixed"]),
                    ("is-low", tr("не удалось проверить"), c["unverified"])])
    return (f'<section class="mint-verdict mint-verdict--{kind}" aria-label="{html.escape(label)}">'
            f'<div class="mint-stamp">{html.escape(label)}</div>{tally}</section>')


def split_source(label):
    """«📄 файл › раздел (итог … · dense …)» → (файл, раздел, подробности); формат — search.search_parent_child."""
    text = label[2:].strip() if label.startswith("📄") else label.strip()
    meta = ""
    m = re.search(r" \((?:" + re.escape(tr("итог")) + r" |rerank)", text)
    if m and text.endswith(")"):
        text, meta = text[:m.start()], text[m.start() + 2:-1]
    doc, _, path = text.partition(" › ")
    return doc.strip(), path.strip(), meta.strip()


def sources_html(sources):
    items = []
    for i, label in enumerate(sources):
        doc, path, meta = split_source(str(label))
        doc_html = html.escape(doc) + (f" <span>› {html.escape(path)}</span>" if path else "")
        meta_html = f'<span class="mint-src__meta">{html.escape(meta)}</span>' if meta else "<span></span>"
        items.append(f'<li style="--i:{i}"><span class="mint-src__n">{i + 1}</span>'
                     f'<span class="mint-src__doc">{doc_html}</span>{meta_html}</li>')
    return f'<ol class="mint-sources">{"".join(items)}</ol>'


def document_progress(step):
    """Read-only progress. Only the active step's controls are mounted."""
    labels = [tr("Документы"), tr("Задание"), tr("Черновик")]
    items = []
    for i, title in enumerate(labels, 1):
        state = "done" if i < step else "here" if i == step else "next"
        current = ' aria-current="step"' if i == step else ''
        badge = '✓' if i < step else str(i)
        items.append(f'<li class="{state}"{current}><span>{badge}</span>{html.escape(title)}</li>')
    st.markdown('<ol class="mint-progress">' + ''.join(items) + '</ol>', unsafe_allow_html=True)


def document_card(title, description, *, icon="sources"):
    path = {"template": "M5 3h9l5 5v13H5z M14 3v6h5 M9 13h6 M9 17h4",
            "sources": "M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14",
            "target": "M20 12a8 8 0 1 1-8-8 M16 12a4 4 0 1 1-4-4 M12 12l8-8 M16 8V4l4-3v3h3l-3 4z",
            "chat": "M6 4H18Q21 4 21 7V15Q21 18 18 18H10L4 22V17Q3 16 3 15V7Q3 4 6 4Z M7 9H17 M7 13H13"}[icon]
    st.markdown(f'<div class="mint-doc-card"><svg viewBox="0 0 24 24" aria-hidden="true">'
                f'<path d="{path}"/></svg><div><strong>{html.escape(title)}</strong>'
                f'<div>{html.escape(description)}</div></div></div>', unsafe_allow_html=True)


def document_preview_html(markdown):
    """Use the Word block grammar, never render untrusted links, images or HTML."""
    from ..draft_full_word import _blocks

    def inline(text):
        escaped = html.escape(text)
        return re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", escaped).replace("\n", "<br>")

    try:
        blocks = _blocks(markdown.splitlines())
    except ValueError:
        # Unsupported Word syntax must still be readable, including incomplete tables.
        blocks = [("paragraph", markdown)]
    return _document_blocks_html(blocks, inline)


def _document_blocks_html(blocks, inline):
    out = ['<article class="mint-paper">']
    for kind, text in blocks:
        if kind == "table":
            out.append('<div class="mint-table"><table>')
            for i, row in enumerate(text):
                tag = "th" if i == 0 else "td"
                cells = "".join(f"<{tag}>{inline(value)}</{tag}>" for value in row)
                out.append(f"<tr>{cells}</tr>")
            out.append("</table></div>")
        elif kind == "subheading":
            out.append(f'<h4>{inline(text)}</h4>')
        elif kind == "bullet":
            out.append(f'<p>• {inline(text)}</p>')
        else:
            out.append(f'<p>{inline(text)}</p>')
    return "".join(out) + "</article>"


# Bound matching cost, including repetitive or unusually large model responses.
_DIFF_MAX_TOKENS = 4000
_DIFF_MAX_PAIRS = 1000000


def _marked(text, tag):
    return f"<{tag}>" + html.escape(text) + f"</{tag}>" if text else ""


def _word_changes(old, new):
    """Exact text, escaped before markup; no interpretation of model HTML."""
    if old == new:
        return html.escape(old)
    a = re.findall(r"\w+|[^\w\s]|\s+", old)
    b = re.findall(r"\w+|[^\w\s]|\s+", new)
    if len(a) + len(b) > _DIFF_MAX_TOKENS or len(a) * len(b) > _DIFF_MAX_PAIRS:
        return _marked(old, "del") + _marked(new, "ins")
    out = []
    for kind, i, j, k, l in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if kind == "equal":
            out.append(html.escape("".join(a[i:j])))
        else:
            out.append(_marked("".join(a[i:j]), "del"))
            out.append(_marked("".join(b[k:l]), "ins"))
    return "".join(out)


def _table_changes(old, new):
    """Pair rows only by an unchanged, unique first-column value."""
    if old[0] != new[0]:
        return None
    a, b = [r[0] for r in old[1:]], [r[0] for r in new[1:]]
    a_keys, b_keys = set(a), set(b)
    if any(not k for k in a + b) or len(a_keys) != len(a) or len(b_keys) != len(b):
        return None
    if not a_keys.intersection(b_keys) and (a or b):
        return None
    if [k for k in a if k in b_keys] != [k for k in b if k in a_keys]:
        return None
    old_rows, new_rows = dict(zip(a, old[1:])), dict(zip(b, new[1:]))
    out = ['<div class="mint-table"><table><tr>']
    out.extend(f"<th>{html.escape(cell)}</th>" for cell in old[0])
    out.append("</tr>")
    for kind, i, j, k, l in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if kind == "equal":
            for key in a[i:j]:
                out.append("<tr>" + "".join(f"<td>{_word_changes(x, y)}</td>"
                           for x, y in zip(old_rows[key], new_rows[key])) + "</tr>")
        else:
            for key in a[i:j]:
                out.append("<tr>" + "".join(f"<td>{_marked(x, 'del')}</td>" for x in old_rows[key]) + "</tr>")
            for key in b[k:l]:
                out.append("<tr>" + "".join(f"<td>{_marked(x, 'ins')}</td>" for x in new_rows[key]) + "</tr>")
    return "".join(out) + "</table></div>"


def document_changes_html(before, after, edits):
    """Show exact patches plus contextual table comparison when safely aligned.

    Table parsing uses the Word grammar. Exact patch text is never hidden by
    normalization of Markdown or a failed/ambiguous table match.
    """
    from ..draft_full_word import _blocks

    out = ['<article class="mint-paper mint-edit-diff">']
    # Exact patch view remains authoritative even for whitespace/format changes.
    for edit in edits:
        out.append('<div class="mint-edit-patch">' + _word_changes(edit["old"], edit["new"]) + "</div>")
    try:
        old, new = _blocks(before.splitlines()), _blocks(after.splitlines())
    except ValueError:
        return "".join(out) + "</article>"
    # Align complete unchanged blocks first, never pair tables across a mixed
    # insertion/replacement region. Repeated equal tables are ambiguous.
    def signature(block):
        kind, value = block
        return kind, tuple(map(tuple, value)) if kind == "table" else value

    a, b = list(map(signature, old)), list(map(signature, new))
    if len(a) + len(b) > _DIFF_MAX_TOKENS or len(a) * len(b) > _DIFF_MAX_PAIRS:
        return "".join(out) + "</article>"
    for kind, i, j, k, l in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if kind != "replace" or j-i != 1 or l-k != 1 or a[i][0] != "table" or b[k][0] != "table":
            continue
        if a.count(a[i]) != 1 or b.count(b[k]) != 1:
            continue
        # A shared stable header and unique row keys are required for cell diff.
        left, right = old[i][1], new[k][1]
        if len(left) + len(right) > _DIFF_MAX_TOKENS or len(left) * len(right) > _DIFF_MAX_PAIRS:
            continue
        table = _table_changes(left, right)
        if table is not None:
            out.append(table)
        else:
            # The table is located, but cell correspondence is not reliable.
            for rows, tag, label in ((left, "del", tr("Сейчас")), (right, "ins", tr("Предложение"))):
                out.append("<p>" + html.escape(label) + "</p>")
                out.append(_document_blocks_html([("table", rows)], lambda value: _marked(value, tag)))
    return "".join(out) + "</article>"
