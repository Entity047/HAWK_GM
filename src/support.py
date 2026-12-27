"""Поддержка (/support): форма обращения и список «Мои обращения».

Страница открывается из верхнего меню (пункт «ПОДДЕРЖКА» после «ПОПОЛНЕНИЕ»). Доступна только после
входа: обращение привязывается к аккаунту, почта подставляется из профиля.
Обращения хранятся в таблице support_tickets (users.db).
Администратор (db.ADMINS) дополнительно видит блок «Все обращения» —
обращения всех пользователей с полным текстом — и может закрыть обращение
или открыть его снова (POST /support/status).
"""

from __future__ import annotations

import logging
import re
from html import escape
from urllib.parse import parse_qs

from src import auth, db, errors, templates
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.support")

PATH = "/support"
PATH_STATUS = "/support/status"

TOPICS = {
    "access": "Доступ к аккаунту",
    "order": "Проблема с заказом",
    "payment": "Оплата и баланс",
    "seller": "Статус продавца",
    "tech": "Техническая неисправность",
    "other": "Другое",
}
STATUSES = {"open": "В работе", "closed": "Закрыто"}
MAX_MESSAGE = 4000
ADMIN_LIMIT = 200

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _parse_form(body: bytes) -> dict[str, str]:
    parsed = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {k: (v[0] if v else "") for k, v in parsed.items()}


def _format_date(iso: str) -> str:
    try:
        y, m, d = iso.split("T")[0].split("-")
        return f"{d}.{m}.{y}"
    except ValueError:
        return iso


def _topic_options(selected: str) -> str:
    parts = ['<option value="">— выберите тему —</option>']
    for key, title in TOPICS.items():
        sel = " selected" if key == selected else ""
        parts.append(f'<option value="{key}"{sel}>{escape(title)}</option>')
    return "".join(parts)


def _tickets_html(tickets: list[dict]) -> str:
    if not tickets:
        return '<div class="ticket-empty">Обращений пока нет</div>'
    parts: list[str] = []
    for t in tickets:
        status = t.get("status") or "open"
        text = t["message"]
        if len(text) > 160:
            text = text[:160].rstrip() + "…"
        parts.append(
            f'<article class="ticket">'
            f'<div class="ticket-head"><span class="ticket-id">№{int(t["id"])}</span>'
            f'<span class="ticket-status {escape(status)}">{escape(STATUSES.get(status, status))}</span></div>'
            f'<div class="ticket-topic">{escape(TOPICS.get(t["topic"], t["topic"]))}</div>'
            f'<div class="ticket-text">{escape(text)}</div>'
            f'<div class="ticket-date">{_format_date(t["created_at"])} · ответ придёт на {escape(t["email"])}</div>'
            f'</article>'
        )
    return "".join(parts)


def _admin_tickets_html(username: str, notice: str = "") -> str:
    """Блок «Все обращения» — только для администратора."""
    if not db.is_admin(username):
        return ""
    tickets = db.get_all_support_tickets(ADMIN_LIMIT)
    total = db.count_support_tickets()
    open_count = sum(1 for t in tickets if (t.get("status") or "open") == "open")
    shown = f"{total}" if total <= len(tickets) else f"последние {len(tickets)} из {total}"
    shown = f"в работе: {open_count} · всего: {shown}"
    if tickets:
        items = []
        for t in tickets:
            status = t.get("status") or "open"
            tid = int(t["id"])
            if status == "closed":
                action, label, cls = "reopen", "Открыть снова", "ticket-btn reopen"
            else:
                action, label, cls = "close", "Закрыть обращение", "ticket-btn"
            items.append(
                f'<article class="ticket admin-ticket" id="ticket-{tid}">'
                f'<div class="ticket-head"><span class="ticket-id">№{int(t["id"])} · '
                f'<span class="ticket-author">{escape(t["username"])}</span></span>'
                f'<span class="ticket-status {escape(status)}">{escape(STATUSES.get(status, status))}</span></div>'
                f'<div class="ticket-topic">{escape(TOPICS.get(t["topic"], t["topic"]))}</div>'
                f'<div class="ticket-text full">{escape(t["message"])}</div>'
                f'<div class="ticket-date">{_format_date(t["created_at"])} · '
                f'<a href="mailto:{escape(t["email"])}">{escape(t["email"])}</a></div>'
                f'<form class="ticket-actions" method="POST" action="{PATH_STATUS}">'
                f'<input type="hidden" name="ticket_id" value="{tid}">'
                f'<input type="hidden" name="action" value="{action}">'
                f'<button type="submit" class="{cls}" aria-label="{label}: №{tid}">{label}</button>'
                f'</form>'
                f'</article>'
            )
        body = "".join(items)
    else:
        body = '<div class="ticket-empty">Обращений пока нет</div>'
    return (f'<section class="tickets admin-tickets" id="admin-tickets" aria-labelledby="admin-tickets-title">'
            f'<div class="tickets-title" id="admin-tickets-title">Все обращения '
            f'<span class="admin-badge-mini">Администратор</span>'
            f'<span class="tickets-count">{shown}</span></div>'
            + (f'<div class="support-notice" role="status">{escape(notice)}</div>' if notice else "")
            + f'{body}</section>')


def _render(request: Request, user: dict, *, topic: str = "", email: str | None = None,
            message: str = "", notice: str = "", error: str = "", admin_notice: str = "") -> Response:
    account = db.get_account_full(user["username"]) or {}
    if email is None:
        email = account.get("email") or ""
    context = {
        "NOTICE": (f'<div class="support-notice" role="status">{escape(notice)}</div>' if notice else ""),
        "ERROR": (f'<div class="support-error" role="alert">{escape(error)}</div>' if error else ""),
        "TOPIC_OPTIONS": _topic_options(topic),
        "EMAIL": escape(email),
        "MESSAGE_TEXT": escape(message),
        "TICKETS": _tickets_html(db.get_support_tickets(user["username"])),
        "ADMIN_TICKETS": _admin_tickets_html(user["username"], admin_notice),
    }
    try:
        body = templates.render("support", detect(request), context)
    except templates.TemplateNotFound as exc:
        log.error("Не найден шаблон: %s", exc)
        return Response.not_found("support.html не найден")
    return Response.html(body)


def handler(request: Request) -> Response:
    user = auth.get_current_user(request)
    if user is None:
        return Response.redirect("/login")

    if request.method != "POST":
        ticket = request.query_get("sent") or ""
        notice = (f"Обращение №{ticket} отправлено. Мы ответим на указанную почту в течение 24 часов."
                  if ticket.isdigit() else "")
        admin_notice = ""
        changed = request.query_get("closed") or request.query_get("reopened") or ""
        if changed.isdigit() and db.is_admin(user["username"]):
            admin_notice = (f"Обращение №{changed} закрыто." if request.query_get("closed")
                            else f"Обращение №{changed} снова в работе.")
        return _render(request, user, notice=notice, admin_notice=admin_notice)

    form = _parse_form(request.body)
    topic = form.get("topic", "").strip()
    email = form.get("email", "").strip()
    message = form.get("message", "").strip()

    error = ""
    if topic not in TOPICS:
        error = "Выберите тему обращения"
    elif not _EMAIL_RE.match(email):
        error = "Укажите корректную почту для ответа"
    elif len(message) < 10:
        error = "Опишите проблему подробнее (не меньше 10 символов)"
    elif len(message) > MAX_MESSAGE:
        error = f"Сообщение слишком длинное (максимум {MAX_MESSAGE} символов)"
    if error:
        return _render(request, user, topic=topic, email=email, message=message, error=error)

    ticket_id = db.create_support_ticket(user["username"], topic, email, message)
    # PRG: после отправки — GET, чтобы обновление страницы не дублировало обращение.
    return Response.redirect(f"{PATH}?sent={ticket_id}", status=303)


def handle_status(request: Request) -> Response:
    """POST /support/status — закрыть или снова открыть обращение (только администратор)."""
    user = auth.get_current_user(request)
    if user is None:
        return Response.redirect("/login")
    if not db.is_admin(user["username"]):
        raise errors.HTTPError(403, "Менять статус обращений может только администратор")
    if request.method != "POST":
        return Response.redirect(PATH)

    form = _parse_form(request.body)
    ticket = form.get("ticket_id", "").strip()
    action = form.get("action", "")
    if not ticket.isdigit() or action not in ("close", "reopen"):
        raise errors.HTTPError(400, "Некорректный запрос")
    status, key = ("closed", "closed") if action == "close" else ("open", "reopened")
    if not db.set_support_ticket_status(int(ticket), status):
        raise errors.HTTPError(404, f"Обращение №{ticket} не найдено")
    return Response.redirect(f"{PATH}?{key}={ticket}#admin-tickets", status=303)


register(PATH, handler)
register(PATH_STATUS, handle_status)
