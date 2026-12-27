"""Страница «Форум» (/forum): темы = товары магазина, у каждой своя ветка комментариев.

Карточка темы ведёт на /product?id=N#comments — там обсуждение, лайки и модерация.
Статусы тем: «Закреплено» и «Закрыто» ставит модератор, «Горячее» — 3+ комментария
за неделю или 5+ лайков, «Новое» — товар выставлен за последние 7 дней.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from html import escape

from src import db, templates
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.forum")

PATH = "/forum"

# Обратное соответствие названия категории (в БД) и значения фильтра на странице.
_CATEGORY_KEYS = {
    "Компьютеры и комплектующие": "computers",
    "Электроника": "electronics",
    "Носимая электроника": "wearables",
    "Аксессуары": "accessories",
    "Одежда и обувь": "clothing",
    "Косметика и парфюмерия": "cosmetics",
}
_TAGS = {"pinned": "Закреплено", "closed": "Закрыто", "hot": "Горячее", "new": "Новое"}

_LIKE_ICON = ('<svg class="icon-svg" viewBox="0 0 24 24"><path d="M1 21h4V9H1v12zm22-11c0-1.1-.9-2-2-2h-6.31'
              'l.95-4.57.03-.32c0-.41-.17-.79-.44-1.06L14.17 1 7.59 7.59C7.22 7.95 7 8.45 7 9v10c0 1.1.9 2 2 '
              '2h9c.83 0 1.54-.5 1.84-1.22l3.02-7.05c.09-.23.14-.47.14-.73v-2z"/></svg>')
_COMMENT_ICON = ('<svg class="icon-svg" viewBox="0 0 24 24"><path d="M21 6h-2v9H6v2c0 .55.45 1 1 1h11l4 4V7c0'
                 '-.55-.45-1-1-1zm-4 6V3c0-.55-.45-1-1-1H3c-.55 0-1 .45-1 1v14l4-4h10c.55 0 1-.45 1-1z"/></svg>')


def _status(topic: dict, week_ago: str) -> str:
    if topic["forum_closed"]:
        return "closed"
    if topic["recent_comments"] >= 3 or topic["likes"] >= 5:
        return "hot"
    if topic["created_at"] and topic["created_at"] >= week_ago:
        return "new"
    return "active"


def _short_date(iso: str) -> str:
    try:
        dt = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    return dt.strftime("%d.%m %H:%M")


def _render_topic(topic: dict, week_ago: str) -> str:
    pid = int(topic["id"])
    status = _status(topic, week_ago)
    tag_key = "pinned" if topic["forum_pinned"] else status
    tag = f'<span class="product-tag {tag_key}">{_TAGS[tag_key]}</span>' if tag_key in _TAGS else ""
    activity = topic["last_comment_at"] or topic["created_at"] or ""
    when = _short_date(activity)
    footer_date = (f'Ответ {when}' if topic["last_comment_at"] else when) or "Каталог HAWK"
    image = escape(topic["image"] or "")
    sku = f"HWK-{pid:05d}"
    desc = topic["tagline"] or ""
    css = "product-card" + (" pinned" if topic["forum_pinned"] else "") + ("" if image else " no-image")
    return f"""<a href="/product?id={pid}#comments" class="{css}" data-sku="{sku}" data-title="{escape(topic['name'])}" data-category="{_CATEGORY_KEYS.get(topic['category'], 'other')}" data-status="{status}" data-pinned="{1 if topic['forum_pinned'] else 0}" data-date="{escape(activity or '1970-01-01T00:00:00+00:00')}" data-likes="{topic['likes']}" data-comments="{topic['comments']}">
<div class="product-image" style="background-image:url('{image}')">
{tag}
<span class="product-sku">{sku}</span>
</div>
<div class="product-body">
<div class="product-category">{escape(topic['category'] or 'Другое')}</div>
<div class="product-name">{escape(topic['name'])}</div>
<div class="product-desc">{escape(desc)}</div>
<div class="product-author">
<div class="product-avatar"></div>
<span class="product-author-name">{escape(topic['author'])}</span>
</div>
</div>
<div class="product-footer">
<div class="product-date">{escape(footer_date)}</div>
<div class="product-actions">
<div class="action-btn" title="Лайки">{_LIKE_ICON}<span>{topic['likes']}</span></div>
<div class="action-btn" title="Комментарии">{_COMMENT_ICON}<span>{topic['comments']}</span></div>
</div>
</div>
</a>"""


def handler(request: Request) -> Response:
    platform = detect(request)
    topics = db.forum_topics()
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
    try:
        body = templates.render("forum", platform, {
            "FORUM_TOPICS": "\n".join(_render_topic(t, week_ago) for t in topics),
        })
    except templates.TemplateNotFound as exc:
        log.error("Не найден шаблон: %s", exc)
        return Response.not_found("forum.html не найден")
    return Response.html(body)


register(PATH, handler)
