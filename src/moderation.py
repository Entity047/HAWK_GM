"""Модерация продавцов: заявки на статус самозанятого / ИП / ООО и их документы.

/moderation            — список заявок (по умолчанию только «на проверке», ?all=1 — все)
/moderation/doc?id=N   — открыть файл документа (?download=1 — скачать)
/moderation/decide     — POST: одобрить или отклонить заявку
/moderation/unban      — POST: снять блокировку с пользователя (username)

Доступ — только аккаунтам из db.MODERATORS.
"""

from __future__ import annotations

import logging
from html import escape
from urllib.parse import parse_qs, quote

from src import auth, db, errors, seller_docs, templates
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.moderation")

PATH = "/moderation"
PATH_DOC = "/moderation/doc"
PATH_DECIDE = "/moderation/decide"
PATH_UNBAN = "/moderation/unban"

_DONE_MESSAGES = {
    "approved": "Заявка одобрена — аккаунт продавца верифицирован.",
    "rejected": "Заявка отклонена. Пользователь увидит комментарий в профиле.",
    "unbanned": "Блокировка снята — пользователь снова может войти.",
}

_BANS_STYLE = """<style>
.bans{margin-top:32px}
.bans h2{font-size:16px;font-weight:800;text-transform:uppercase;letter-spacing:.5px;color:#0f172a;margin:0 0 12px}
.ban-row{display:flex;gap:16px;align-items:flex-start;justify-content:space-between;flex-wrap:wrap;background:#fff;
  border:1px solid #fecaca;border-left:4px solid #dc2626;border-radius:6px;padding:14px 16px;margin-bottom:10px}
.ban-row .ban-who{font-weight:800;color:#0f172a}
.ban-row .ban-meta{font-size:12px;color:#64748b;margin-top:4px}
.ban-row .ban-reason{font-size:13px;color:#7f1d1d;margin-top:8px;overflow-wrap:anywhere}
.ban-row form{margin:0}
.ban-row button{background:#fff;border:1px solid #cbd5e1;color:#334155;padding:8px 12px;border-radius:4px;font:inherit;
  font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.4px;cursor:pointer}
.ban-row button:hover{border-color:#2563eb;color:#2563eb}
.bans .muted{font-size:13px;color:#94a3b8}
</style>"""


def _render_bans() -> str:
    bans = db.list_bans()
    if bans:
        rows = "".join(f"""<div class="ban-row">
<div>
<div class="ban-who">{escape(b["display_name"])} <span style="font-weight:600;color:#64748b;">({escape(b["username"])})</span></div>
<div class="ban-meta">Заблокирован {escape(_format_date(b["banned_at"]))} · модератор {escape(b["banned_by"])}</div>
<div class="ban-reason">Причина: {escape(b["ban_reason"])}</div>
</div>
<form method="POST" action="{PATH_UNBAN}">
<input type="hidden" name="username" value="{escape(b["username"])}">
<button type="submit">Разблокировать</button>
</form>
</div>""" for b in bans)
    else:
        rows = '<div class="muted">Заблокированных пользователей нет.</div>'
    return f'{_BANS_STYLE}<section class="bans" aria-labelledby="bans-title"><h2 id="bans-title">Заблокированные пользователи · {len(bans)}</h2>{rows}</section>'



def _require_moderator(request: Request) -> dict | Response:
    user = auth.get_current_user(request)
    if not user:
        return Response.redirect("/login")
    if not db.is_moderator(user["username"]):
        raise errors.HTTPError(403, "Раздел доступен только модераторам")
    return user


def _format_date(iso: str | None) -> str:
    if not iso:
        return "—"
    date_part, _, time_part = iso.partition("T")
    try:
        y, m, d = date_part.split("-")
    except ValueError:
        return iso
    return f"{d}.{m}.{y} {time_part[:5]}".strip()


def _format_size(size: int) -> str:
    if size < 1024 * 1024:
        return f"{max(1, size // 1024)} КБ"
    return f"{size / (1024 * 1024):.1f} МБ"


def _render_docs(app: dict) -> str:
    if not app["documents"]:
        return '<div class="empty">Документы не приложены</div>'
    groups: dict[str, list[dict]] = {}
    for doc in app["documents"]:
        groups.setdefault(doc["doc_type"], []).append(doc)
    parts: list[str] = []
    for doc_type, docs in groups.items():
        files = []
        for doc in docs:
            url = f"{PATH_DOC}?id={doc['id']}"
            name = escape(doc["original_name"])
            if doc["content_type"].startswith("image/"):
                thumb = f'<img src="{url}" alt="" loading="lazy">'
            else:
                thumb = '<span class="pdf">PDF</span>'
            files.append(
                f'<a class="doc-file" href="{url}" target="_blank" rel="noopener">{thumb}'
                f'<span class="doc-file-name" title="{name}">{name}</span>'
                f'<span class="doc-file-size">{_format_size(doc["size"])}</span></a>')
        parts.append(
            f'<div class="doc-group"><div class="doc-type">'
            f'{escape(seller_docs.doc_name(app["account_type"], doc_type))}</div>'
            f'<div class="doc-files">{"".join(files)}</div></div>')
    return "".join(parts)


def _render_app(app: dict) -> str:
    kind = app["account_type"]
    rows = [("Логин", app["username"]), ("Имя на сайте", app.get("display_name") or "—")]
    if app.get("current_type") is None:
        rows.append(("Аккаунт", "удалён"))
    else:
        if app.get("company_name") and kind == "ooo":
            rows.append(("Организация", app["company_name"]))
        rows += [("ФИО", app.get("full_name") or "—"), ("ИНН", app.get("inn") or "—")]
        if kind != "self" and app.get("ogrn"):
            rows.append(("ОГРН" if kind == "ooo" else "ОГРНИП", app["ogrn"]))
        if kind == "ooo" and app.get("kpp"):
            rows.append(("КПП", app["kpp"]))
        rows += [("Телефон", app.get("phone") or "—"), ("Почта", app.get("email") or "—")]
    requisites = "".join(f"<div><span>{escape(k)}</span><b>{escape(str(v))}</b></div>" for k, v in rows)

    status = app["status"]
    status_label = db.SELLER_APPLICATION_STATUSES.get(status, status)
    if status == "pending":
        actions = f"""
            <form method="POST" action="{PATH_DECIDE}" class="decide">
                <input type="hidden" name="application_id" value="{app['id']}">
                <label for="comment-{app['id']}">Комментарий (виден пользователю при отказе)</label>
                <textarea id="comment-{app['id']}" name="comment" maxlength="500" rows="2"
                          placeholder="Например: скан паспорта нечитаем"></textarea>
                <div class="decide-buttons">
                    <button type="submit" name="decision" value="reject" class="btn btn-danger">Отклонить</button>
                    <button type="submit" name="decision" value="approve" class="btn btn-primary">Одобрить</button>
                </div>
            </form>"""
    else:
        comment = f" · «{escape(app['comment'])}»" if app.get("comment") else ""
        actions = (f'<div class="decided">{escape(status_label)} '
                   f'{_format_date(app.get("decided_at"))} · {escape(app.get("decided_by") or "")}'
                   f'{comment}</div>')

    return f"""
        <article class="app-card {status}">
            <header class="app-head">
                <div>
                    <div class="app-title">Заявка №{app['id']} · {escape(db.ACCOUNT_TYPES.get(kind, kind))}</div>
                    <div class="app-date">Отправлена {_format_date(app['created_at'])}</div>
                </div>
                <span class="app-badge {status}">{escape(status_label)}</span>
            </header>
            <div class="app-body">
                <div class="requisites">{requisites}</div>
                <div class="docs">{_render_docs(app)}</div>
            </div>
            {actions}
        </article>"""


def handle_moderation(request: Request) -> Response:
    user = _require_moderator(request)
    if isinstance(user, Response):
        return user
    show_all = request.query_get("all") == "1"
    apps = db.list_seller_applications(include_closed=show_all)
    pending = db.count_pending_seller_applications()
    if apps:
        content = "".join(_render_app(a) for a in apps)
    elif show_all:
        content = '<div class="empty-state">Заявок пока не было.</div>'
    else:
        content = '<div class="empty-state">Новых заявок нет — все проверены.</div>'

    message = _DONE_MESSAGES.get(request.query_get("done") or "", "")
    error = request.query_get("error") or ""
    notice = ""
    if message:
        notice = f'<div class="notice ok">{escape(message)}</div>'
    elif error:
        notice = f'<div class="notice err">{escape(error[:200])}</div>'

    body = templates.render("moderation", detect(request), {
        "PENDING_COUNT": str(pending),
        "FILTER_PENDING": "" if show_all else ' class="active" aria-current="page"',
        "FILTER_ALL": ' class="active" aria-current="page"' if show_all else "",
        "NOTICE": notice,
        "APPLICATIONS": content,
        "BANS": _render_bans(),
    })
    return Response.html(body)


def handle_doc(request: Request) -> Response:
    user = _require_moderator(request)
    if isinstance(user, Response):
        return user
    raw_id = request.query_get("id") or ""
    doc = db.get_seller_document(int(raw_id)) if raw_id.isdigit() else None
    if doc is None:
        raise errors.HTTPError(404, "Документ не найден")
    try:
        data = doc["path"].read_bytes()
    except FileNotFoundError:
        log.error("Файл документа №%s пропал с диска: %s", doc["id"], doc["path"])
        raise errors.HTTPError(404, "Файл документа не найден на сервере")
    mode = "attachment" if request.query_get("download") == "1" else "inline"
    return Response(status=200, body=data, headers={
        "Content-Type": doc["content_type"],
        "Content-Disposition": f"{mode}; filename*=UTF-8''{quote(doc['original_name'])}",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    })


def handle_decide(request: Request) -> Response:
    user = _require_moderator(request)
    if isinstance(user, Response):
        return user
    if request.method != "POST":
        return Response.redirect(PATH)
    parsed = parse_qs(request.body.decode("utf-8", errors="replace"), keep_blank_values=True)
    form = {k: (v[0] if v else "") for k, v in parsed.items()}
    app_id = form.get("application_id", "")
    decision = form.get("decision", "")
    comment = form.get("comment", "").strip()
    if not app_id.isdigit() or decision not in ("approve", "reject"):
        return Response.redirect(f"{PATH}?error=" + quote("Некорректное решение"), status=303)
    ok, err = db.decide_seller_application(int(app_id), decision == "approve",
                                           user["username"], comment)
    if not ok:
        return Response.redirect(f"{PATH}?error=" + quote(err), status=303)
    done = "approved" if decision == "approve" else "rejected"
    return Response.redirect(f"{PATH}?done={done}", status=303)


register(PATH, handle_moderation)
register(PATH_DOC, handle_doc)
def handle_unban(request: Request) -> Response:
    user = _require_moderator(request)
    if isinstance(user, Response):
        return user
    if request.method != "POST":
        return Response.redirect(PATH)
    parsed = parse_qs(request.body.decode("utf-8", errors="replace"), keep_blank_values=True)
    username = (parsed.get("username") or [""])[0]
    if not db.unban_user(username):
        return Response.redirect(f"{PATH}?error=" + quote("Пользователь не найден или не заблокирован"), status=303)
    log.info("Модератор %s разблокировал %s", user["username"], username)
    return Response.redirect(f"{PATH}?done=unbanned", status=303)


register(PATH_DECIDE, handle_decide)
register(PATH_UNBAN, handle_unban)
