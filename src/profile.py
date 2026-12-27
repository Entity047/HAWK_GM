"""Страница «Профиль» (/profile) + действия (/profile/settings, /profile/password,
/profile/upgrade, /profile/delete) и регистрация продавца (/seller_register)."""

from __future__ import annotations

import json
import logging
from html import escape
from urllib.parse import parse_qs, quote

import re
from datetime import date, datetime, timedelta, timezone

from src import auth, db, errors, legal, multipart, qr, seller_docs, templates
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.profile")

PATH = "/profile"
PATH_SETTINGS = "/profile/settings"
PATH_PASSWORD = "/profile/password"
PATH_DELETE = "/profile/delete"
PATH_UPGRADE = "/profile/upgrade"
PATH_SELLER = "/seller_register"
PATH_AVATAR = "/profile/avatar"

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_UPGRADE_FIELDS = ("company_name", "full_name", "inn", "kpp", "ogrn", "phone", "email")


# ---------- утилиты ----------

def _format_date(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        date_part = iso.split("T")[0]
        y, m, d = date_part.split("-")
        return f"{d}.{m}.{y}"
    except Exception:
        return iso


def _format_money(amount: int) -> str:
    return f"{amount:,}".replace(",", " ")


def _parse_form(body: bytes) -> dict[str, str]:
    parsed = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {k: (v[0] if v else "") for k, v in parsed.items()}


def _render_cart_items(cart_rows: list[dict]) -> str:
    if not cart_rows:
        return '<div class="activity-empty">Корзина пуста</div>'

    parts: list[str] = []
    for row in cart_rows:
        product = db.get_product(row["product_id"])
        if not product:
            continue
        name = escape(product["name"])
        price = _format_money(product["price"])
        qty = row["qty"]
        added = _format_date(row.get("added_at", ""))
        parts.append(
            f'''
                    <div class="activity-item">
                        <div class="activity-info">
                            <div class="activity-name">{name}</div>
                            <div class="activity-date">Добавлено: {added} · кол-во: {qty}</div>
                            <div class="activity-actions">
                                <a class="btn-mini" href="/marketplace">В магазин</a>
                                <a class="btn-mini dispute" href="/shopping_cart">Оформить</a>
                            </div>
                        </div>
                        <div class="activity-price">
                            <svg class="coin-icon" viewBox="0 0 24 24"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm0 18c-4.41 0-8-3.59-8-8s3.59-8 8-8 8 3.59 8 8-3.59 8-8 8zm.31-8.86c-1.77-.45-2.34-.94-2.34-1.67 0-.84.79-1.43 2.1-1.43 1.38 0 1.9.66 1.94 1.64h1.71c-.05-1.34-.87-2.57-2.49-2.97V5H10.9v1.69c-1.51.32-2.72 1.3-2.72 2.81 0 1.79 1.49 2.69 3.66 3.21 1.95.46 2.34 1.15 2.34 1.87 0 .53-.39 1.39-2.1 1.39-1.6 0-2.23-.72-2.32-1.64H8.04c.1 1.7 1.36 2.66 2.86 2.97V19h2.34v-1.67c1.52-.29 2.72-1.16 2.73-2.77-.01-2.2-1.9-2.96-3.66-3.42z"/></svg>
                            {price}
                        </div>
                    </div>'''
        )
    return "\n".join(parts)


_DELIVERY_STYLE = """<style>
.delivery-line{display:inline-flex;align-items:center;gap:6px;margin-top:4px;font-size:11px;font-weight:700;color:#92400e;background:#fffbeb;border:1px solid #fde68a;border-radius:4px;padding:3px 8px}
.delivery-line.done{color:#166534;background:#f0fdf4;border-color:#bbf7d0}
.delivery-line svg{width:13px;height:13px;fill:currentColor;flex-shrink:0}
</style>"""

_TRUCK = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 8h-3V4H3c-1.1 0-2 .9-2 2v11h2'
          'c0 1.66 1.34 3 3 3s3-1.34 3-3h6c0 1.66 1.34 3 3 3s3-1.34 3-3h2v-5l-3-4zM6 18.5c-.83 0-1.5-'
          '.67-1.5-1.5s.67-1.5 1.5-1.5 1.5.67 1.5 1.5-.67 1.5-1.5 1.5zm13.5-9 1.96 2.5H17V9.5h2.5zM18 '
          '18.5c-.83 0-1.5-.67-1.5-1.5s.67-1.5 1.5-1.5 1.5.67 1.5 1.5-.67 1.5-1.5 1.5z"/></svg>')


def _delivery_eta(order: dict) -> date | None:
    """Ожидаемая дата доставки: дата покупки + delivery_days (заглушка)."""
    days = order.get("delivery_days")
    if not days:
        return None
    try:
        bought = datetime.fromisoformat(order["created_at"]).date()
    except (KeyError, TypeError, ValueError):
        return None
    return bought + timedelta(days=int(days))


def _plural_days(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} день"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} дня"
    return f"{n} дней"


def _delivery_line(order: dict) -> str:
    eta = _delivery_eta(order)
    if eta is None:
        return ""
    today = datetime.now(timezone.utc).date()
    when = eta.strftime("%d.%m.%Y")
    if eta <= today:
        return f'<div class="delivery-line done">{_TRUCK}Доставлено {when}</div>'
    left = (eta - today).days
    return (f'<div class="delivery-line">{_TRUCK}Доставка через {_plural_days(left)} · '
            f'ожидается {when}</div>')


def _render_orders(orders: list[dict]) -> str:
    if not orders:
        return '<div class="activity-empty">Операций пока нет</div>'

    parts: list[str] = []
    for order in orders:
        if order.get("kind") == "auction_win":
            lot = db.get_lot(order["product_id"])
            name = escape(lot["name"]) if lot else f"Лот #{order['product_id']}"
            link = f'<a class="btn-mini" href="/auction#lot-{order["product_id"]}">Аукцион</a>'
        else:
            product = db.get_product(order["product_id"])
            name = escape(product["name"]) if product else f"Товар #{order['product_id']}"
            link = (f'<a class="btn-mini" href="/product?id={order["product_id"]}#comments">Обсуждение</a>'
                    if product and product.get("status") == "published" else
                    '<a class="btn-mini" href="/forum">Форум</a>')
        price = _format_money(order["price_at_purchase"])
        created = _format_date(order.get("created_at", ""))
        kind_label = {
            "purchase": "Покупка",
            "auction_win": "Победа на аукционе",
            "topup": "Пополнение",
        }.get(order.get("kind", "purchase"), order.get("kind", ""))
        delivery = _delivery_line(order)
        parts.append(
            f'''
                    <div class="activity-item">
                        <div class="activity-info">
                            <div class="activity-name">{name}</div>
                            <div class="activity-date">{created} · {kind_label} · кол-во: {order['qty']}</div>
                            {delivery}
                            <div class="activity-actions">
                                {link}
                            </div>
                        </div>
                        <div class="activity-price">
                            <svg class="coin-icon" viewBox="0 0 24 24"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm0 18c-4.41 0-8-3.59-8-8s3.59-8 8-8 8 3.59 8 8-3.59 8-8 8zm.31-8.86c-1.77-.45-2.34-.94-2.34-1.67 0-.84.79-1.43 2.1-1.43 1.38 0 1.9.66 1.94 1.64h1.71c-.05-1.34-.87-2.57-2.49-2.97V5H10.9v1.69c-1.51.32-2.72 1.3-2.72 2.81 0 1.79 1.49 2.69 3.66 3.21 1.95.46 2.34 1.15 2.34 1.87 0 .53-.39 1.39-2.1 1.39-1.6 0-2.23-.72-2.32-1.64H8.04c.1 1.7 1.36 2.66 2.86 2.97V19h2.34v-1.67c1.52-.29 2.72-1.16 2.73-2.77-.01-2.2-1.9-2.96-3.66-3.42z"/></svg>
                            {price}
                        </div>
                    </div>'''
        )
    return _DELIVERY_STYLE + "\n".join(parts)


# ---------- аукцион ----------

_AUCTION_STYLE = """<style>
.lot-status{display:inline-block;margin-top:6px;padding:3px 8px;border-radius:4px;font-size:11px;font-weight:800;
  text-transform:uppercase;letter-spacing:.4px;background:#e2e8f0;color:#334155}
.lot-status.leading{background:#dbeafe;color:#1e40af}
.lot-status.outbid{background:#fee2e2;color:#991b1b}
.lot-status.won{background:#dcfce7;color:#166534}
.lot-status.lost,.lot-status.closed{background:#f1f5f9;color:#64748b}
.lot-status.watch{background:#fef3c7;color:#92400e}
.lot-note{font-size:12px;color:#64748b;margin-top:4px;line-height:1.4}
</style>"""


def _time_left(iso: str) -> str:
    end = db.parse_time(iso)
    if end is None:
        return ""
    seconds = int((end - datetime.now(timezone.utc)).total_seconds())
    if seconds <= 0:
        return "заканчиваются"
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{_plural_days(days)} {hours} ч"
    if hours:
        return f"{hours} ч {minutes} мин"
    return f"{max(1, minutes)} мин"


def lot_status(lot: dict, username: str) -> tuple[str, str, str]:
    """(css-класс, статус, пояснение) лота с точки зрения пользователя."""
    price = _format_money(lot["current_price"])
    my_bid = lot.get("my_bid") or 0
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if lot["status"] == "active":
        if lot["starts_at"] > now_iso:
            return "watch", "Скоро старт", f"Торги начнутся {_format_date(lot['starts_at'])} · старт {price} $"
        left = f"До конца торгов: {_time_left(lot['ends_at'])}"
        if lot["leader"] == username:
            return "leading", "Вы лидируете", f"Ваша ставка {price} $ заморожена · {left}"
        if my_bid:
            return "outbid", "Ставку перебили", (f"Ваша ставка {_format_money(my_bid)} $ возвращена, "
                                                 f"текущая цена {price} $ · {left}")
        return "watch", "Отслеживаете", f"Текущая цена {price} $ · {left}"
    if lot["status"] == "sold":
        if lot["winner"] == username:
            return "won", "Выигран", f"Победа за {_format_money(lot['final_price'])} $ · закрыт {_format_date(lot['closed_at'])}"
        note = f"Продан за {_format_money(lot['final_price'])} $"
        return "lost", "Не выигран" if my_bid else "Завершён", note + (" · ваша ставка возвращена" if my_bid else "")
    if lot["status"] == "unsold":
        why = "резервная цена не достигнута" if lot.get("close_reason") == "reserve" else "ставок не было"
        return "closed", "Без победителя", f"Торги завершены: {why}" + (" · ставка возвращена" if my_bid else "")
    return "closed", "Лот снят", "Администрация сняла лот с торгов" + (" · ставка возвращена" if my_bid else "")


def _render_auction(username: str, orders: list[dict]) -> str:
    lots = db.user_auction_lots(username)
    if not lots:
        return ('<div class="activity-empty">Вы пока не участвуете в торгах. Сделайте ставку или '
                'добавьте лот в избранное на странице <a href="/auction">«Аукцион»</a> — '
                'его статус появится здесь.</div>')
    wins = {o["product_id"]: o for o in orders if o.get("kind") == "auction_win"}
    parts = []
    for lot in lots:
        css, label, note = lot_status(lot, username)
        delivery = _delivery_line(wins[lot["id"]]) if lot["id"] in wins else ""
        fav = " · в избранном" if lot.get("favorite") else ""
        parts.append(f"""
                    <div class="activity-item" id="auction-lot-{lot['id']}">
                        <div class="activity-info">
                            <div class="activity-name">{escape(lot['name'])}</div>
                            <div class="activity-date">Лот №{lot['id']} · участников: {lot['bidders']}{fav}</div>
                            <span class="lot-status {css}">{escape(label)}</span>
                            <div class="lot-note">{escape(note)}</div>
                            {delivery}
                            <div class="activity-actions">
                                <a class="btn-mini" href="/auction#lot-{lot['id']}">Открыть лот</a>
                            </div>
                        </div>
                        <div class="activity-price">
                            <svg class="coin-icon" viewBox="0 0 24 24"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm0 18c-4.41 0-8-3.59-8-8s3.59-8 8-8 8 3.59 8 8-3.59 8-8 8z"/></svg>
                            {_format_money(lot['current_price'])}
                        </div>
                    </div>""")
    return _AUCTION_STYLE + _DELIVERY_STYLE + "".join(parts)


# ---------- статус продавца ----------

_UPGRADE_STYLE = """<style>
.status-badge{display:inline-block;padding:3px 8px;border-radius:4px;background:#e0e7ff;color:#3730a3;font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.4px}
.requisites{display:grid;gap:6px;font-size:12px;color:#475569;background:#fff;border:1px solid #e2e8f0;border-radius:4px;padding:10px}
.requisites div{display:flex;justify-content:space-between;gap:10px}
.requisites span{flex-shrink:0}
.requisites b{color:#0f172a;text-align:right;overflow-wrap:anywhere}
.upgrade-note{font-size:11px;color:#64748b;line-height:1.5}
.app-status{font-size:12px;line-height:1.5;border-radius:4px;padding:8px 10px;border:1px solid #e2e8f0;background:#f8fafc;color:#334155}
.app-status b{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.4px}
.app-status.pending{background:#fffbeb;border-color:#fde68a;color:#78350f}
.app-status.approved{background:#f0fdf4;border-color:#bbf7d0;color:#14532d}
.app-status.rejected{background:#fef2f2;border-color:#fecaca;color:#7f1d1d}
a.btn.seller-btn{display:flex;align-items:center;justify-content:center;text-align:center;text-decoration:none;box-sizing:border-box}
</style>"""


def _render_application(app: dict | None) -> str:
    """Плашка о последней заявке продавца: на проверке / одобрена / отклонена."""
    if not app or app["status"] not in ("pending", "approved", "rejected"):
        return ""
    status = app["status"]
    docs = len(app.get("documents") or [])
    text = {
        "pending": f"Документов: {docs}. Модератор проверит заявку в течение 3 рабочих дней.",
        "approved": "Документы проверены, можно продавать.",
        "rejected": "Исправьте данные и отправьте заявку заново.",
    }[status]
    comment = (f"<br>Комментарий модератора: {escape(app['comment'])}"
               if status == "rejected" and app.get("comment") else "")
    return (f'<div class="app-status {status}"><b>Заявка №{app["id"]} от '
            f'{_format_date(app["created_at"])} · {db.SELLER_APPLICATION_STATUSES[status]}</b>'
            f'{escape(text)}{comment}</div>')


def _render_upgrade(account: dict) -> str:
    """Блок «Статус продавца» в профиле: текущий статус + кнопка на /seller_register."""
    current = account.get("account_type") or "person"
    application = _render_application(db.latest_seller_application(account["username"]))
    seller_links = ""
    if current in db.SELLER_TYPES:
        if db.can_sell(account):
            seller_links += (f'<a href="/product/create" class="btn btn-primary seller-btn">'
                             f'Создать товар</a>')
        seller_links += f'<a href="/my_products" class="btn btn-outline seller-btn">Мои товары</a>'
    moderation = ""
    if db.is_moderator(account["username"]):
        pending = db.count_pending_seller_applications()
        moderation = (f'<a href="/moderation" class="btn btn-outline seller-btn">'
                      f'Модерация продавцов ({pending} на проверке)</a>')
    if db.is_admin(account["username"]):
        moderation += ('<a href="/auction/create" class="btn btn-outline seller-btn">'
                       'Создать лот аукциона</a>')

    if current == "person":
        intro = ('<div class="upgrade-note">Сейчас у вас аккаунт покупателя. Чтобы продавать, '
                 'оформите статус самозанятого, ИП или ООО — данные и документы заполняются '
                 'на странице регистрации продавца.</div>')
        button = "Стать продавцом"
    else:
        rows = [("Статус", db.ACCOUNT_TYPES.get(current, current))]
        if account.get("company_name"):
            rows.append(("Организация", account["company_name"]))
        rows += [("ФИО", account.get("full_name") or "—"), ("ИНН", account.get("inn") or "—")]
        if account.get("ogrn"):
            rows.append(("ОГРН" if current == "ooo" else "ОГРНИП", account["ogrn"]))
        if account.get("kpp"):
            rows.append(("КПП", account["kpp"]))
        intro = ('<div class="requisites">' + "".join(
            f"<div><span>{escape(k)}</span><b>{escape(str(v))}</b></div>" for k, v in rows
        ) + '</div><div class="upgrade-note">Сменить статус или обновить реквизиты можно на странице '
            'регистрации продавца. После изменения аккаунт снова пройдёт проверку.</div>')
        button = "Изменить статус продавца"

    return f"""{_UPGRADE_STYLE}
                <div class="security-box" id="seller-status">
                    <div class="security-header">
                        <svg viewBox="0 0 24 24"><path d="M20 6h-4V4c0-1.11-.89-2-2-2h-4c-1.11 0-2 .89-2 2v2H4c-1.11 0-1.99.89-1.99 2L2 19c0 1.11.89 2 2 2h16c1.11 0 2-.89 2-2V8c0-1.11-.89-2-2-2zm-6 0h-4V4h4v2z"/></svg>
                        Статус продавца
                    </div>
                    {application}
                    {intro}
                    {seller_links}
                    <a href="{PATH_SELLER}" class="btn {"btn-outline" if seller_links else "btn-primary"} seller-btn">{button}</a>
                    {moderation}
                </div>"""


def _apply_upgrade(username: str, form: dict[str, str],
                   files: list[multipart.UploadedFile]) -> tuple[str, str]:
    """Проверить реквизиты и документы, сменить статус и сохранить заявку.

    Вернуть (ошибка, тип) — ошибка пустая при успехе."""
    kept = {k: form.get(k, "").strip() for k in _UPGRADE_FIELDS}
    kind = form.get("account_type", "")
    if kind not in legal.LEGAL_TYPES:
        return "Выберите статус: самозанятый, ИП или ООО", kind
    email = kept["email"]
    if not email or len(email) > 120 or not _EMAIL_RE.match(email):
        return "Для самозанятых, ИП и ООО нужна корректная почта", kind
    err, data = legal.validate_requisites(kind, kept)
    if err:
        return err, kind
    err, documents = seller_docs.validate(kind, files)
    if err:
        return err, kind
    ok, err = db.upgrade_account(username, kind, email=email, **data)
    if not ok:
        return err, kind
    db.create_seller_application(username, kind, documents)
    return "", kind


def _upgraded_message(kind: str) -> str:
    return (f"Статус «{db.ACCOUNT_TYPES[kind]}» оформлен. "
            "Аккаунт ожидает проверки модератором.")


def avatar_url(username: str, stored_name: str) -> str:
    """Адрес фото профиля; имя файла в ?v= сбрасывает кэш браузера после замены."""
    return f"{PATH_AVATAR}?u={quote(username)}&v={quote(stored_name[:8])}"


_AVATAR_STYLE = """<style>
.avatar-upload{margin:0 30px 20px;padding:14px 16px;border:1px dashed #cbd5e1;border-radius:6px;background:#f8fafc}
.avatar-upload-title{font-size:11px;font-weight:800;color:#64748b;text-transform:uppercase;letter-spacing:1px;margin-bottom:10px}
.avatar-upload-row{display:flex;align-items:center;gap:12px}
.avatar-upload-preview{flex:0 0 56px;width:56px;height:56px;border-radius:6px;background:#cbd5e1 center/cover no-repeat;border:2px solid #e2e8f0}
.avatar-upload-actions{display:flex;flex-wrap:wrap;gap:8px;flex:1;min-width:0}
.avatar-upload form{margin:0}
.avatar-upload-btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;padding:9px 12px;border-radius:4px;
  font:inherit;font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.5px;cursor:pointer;
  background:#2563eb;color:#fff;border:1px solid #2563eb}
.avatar-upload-btn:hover{background:#1d4ed8}
.avatar-upload-btn.secondary{background:#fff;color:#ef4444;border-color:#fca5a5}
.avatar-upload-btn.secondary:hover{background:#fef2f2}
.avatar-upload-btn:focus-within{outline:2px solid #93c5fd;outline-offset:2px}
.avatar-upload input[type=file]{position:absolute;width:1px;height:1px;opacity:0;pointer-events:none}
.avatar-upload-hint{font-size:11px;color:#94a3b8;margin-top:8px}
.avatar-upload noscript button{margin-top:8px}
@media (max-width:900px){.avatar-upload{margin:0 20px 20px}}
</style>"""

_AVATAR_SCRIPT = """<script>
(() => {
  const form = document.getElementById('avatar-form');
  if (!form) return;
  const input = form.querySelector('input[type=file]');
  input.addEventListener('change', () => {
    const file = input.files[0];
    if (!file) return;
    if (file.size > %d) { alert('Фото больше 5 МБ — выберите файл поменьше.'); input.value = ''; return; }
    const url = URL.createObjectURL(file);
    document.querySelectorAll('.avatar-large, .avatar-upload-preview')
      .forEach(el => el.style.backgroundImage = `url('${url}')`);
    form.submit();
  });
})();
</script>""" % db.AVATAR_MAX_BYTES


def _render_avatar(account: dict) -> tuple[str, str]:
    """(блок аватара в шапке профиля, форма загрузки фото под данными профиля)."""
    stored = account.get("avatar") or ""
    style = ""
    if stored:
        style = f' style="background-image:url(\'{escape(avatar_url(account["username"], stored))}\');"'
    header = f'<div class="avatar-large"{style} role="img" aria-label="Фото профиля"></div>'
    remove = ""
    if stored:
        remove = f"""<form method="POST" action="{PATH_AVATAR}">
<input type="hidden" name="remove" value="1">
<button type="submit" class="avatar-upload-btn secondary">Удалить фото</button>
</form>"""
    preview_style = style or ' style="background-image:url(\'https://placehold.co/300x300/1c3d5a/white?text=Agent\');"'
    form = f"""{_AVATAR_STYLE}
<section class="avatar-upload" aria-labelledby="avatar-upload-title">
<div class="avatar-upload-title" id="avatar-upload-title">Фото профиля</div>
<div class="avatar-upload-row">
<div class="avatar-upload-preview"{preview_style} aria-hidden="true"></div>
<div class="avatar-upload-actions">
<form method="POST" action="{PATH_AVATAR}" enctype="multipart/form-data" id="avatar-form">
<label class="avatar-upload-btn">
<input type="file" name="photo" accept="image/jpeg,image/png" required>
{"Заменить фото" if stored else "Добавить фото"}
</label>
<noscript><button type="submit" class="avatar-upload-btn">Загрузить</button></noscript>
</form>
{remove}
</div>
</div>
<div class="avatar-upload-hint">JPG или PNG, до {db.AVATAR_MAX_BYTES // (1024 * 1024)} МБ</div>
</section>
{_AVATAR_SCRIPT}"""
    return header, form


# Содержимое QR для выдачи заказа. Пока заглушка: пункт выдачи сканирует код и видит логин.
PICKUP_QR_PREFIX = "HAWK-PICKUP:"

_QR_STYLE = """<style>
.pickup-qr{margin:0 30px 20px;padding:14px 16px;border:1px solid #e2e8f0;border-radius:6px;background:#fff}
.pickup-qr-title{font-size:11px;font-weight:800;color:#64748b;text-transform:uppercase;letter-spacing:1px;margin-bottom:10px;
  display:flex;align-items:center;justify-content:space-between;gap:8px}
.pickup-qr-badge{font-size:9px;font-weight:800;letter-spacing:.5px;padding:3px 6px;border-radius:3px;background:#fef3c7;color:#92400e}
.pickup-qr-row{display:flex;flex-direction:column;align-items:center;gap:10px;text-align:center}
.pickup-qr-code{width:100%;max-width:168px;aspect-ratio:1;border:1px solid #e2e8f0;border-radius:4px;overflow:hidden;background:#fff}
.pickup-qr-code svg{display:block;width:100%;height:100%}
.pickup-qr-login{font-size:13px;font-weight:800;color:#0f172a;overflow-wrap:anywhere;letter-spacing:.3px}
.pickup-qr-hint{font-size:11px;color:#64748b;line-height:1.45;margin-top:4px}
@media (max-width:900px){.pickup-qr{margin:0 20px 20px}}
</style>"""


def _render_pickup_qr(username: str) -> str:
    """QR из логина пользователя — будущий способ забрать товар в пункте выдачи."""
    try:
        code = qr.svg(PICKUP_QR_PREFIX + username, label=f"QR-код для получения заказов: {escape(username)}")
    except ValueError:
        log.error("Логин %r слишком длинный для QR", username)
        return ""
    return f"""{_QR_STYLE}
<section class="pickup-qr" aria-labelledby="pickup-qr-title">
<div class="pickup-qr-title" id="pickup-qr-title">QR для получения заказов <span class="pickup-qr-badge">Скоро</span></div>
<div class="pickup-qr-row">
<div class="pickup-qr-code">{code}</div>
<div>
<div class="pickup-qr-login">{escape(username)}</div>
<div class="pickup-qr-hint">Покажите код в пункте выдачи, чтобы забрать товар. Функция пока в разработке.</div>
</div>
</div>
</section>"""


def _render_page(request: Request, user: dict, message: str = "", error: str = "") -> Response:
    platform = detect(request)
    account = db.get_account_full(user["username"])
    if account is None:
        return Response.redirect("/login")

    cart_rows = db.get_cart(user["username"])
    cart_html = _render_cart_items(cart_rows)
    db.settle_auctions()  # закрыть истёкшие торги до чтения заказов (победа = заказ)
    orders = db.get_orders(user["username"], limit=50)
    orders_html = _render_orders(orders[:20])
    auction_html = _render_auction(user["username"], orders)
    avatar_html, avatar_form = _render_avatar(account)

    context = {
        "AVATAR": avatar_html,
        "AVATAR_FORM": avatar_form,
        "PICKUP_QR": _render_pickup_qr(account["username"]),
        "USERNAME": escape(account["username"]),
        "DISPLAY_NAME": escape(account["display_name"]),
        "FIRST_NAME": escape(account["first_name"]),
        "LAST_NAME": escape(account["last_name"]),
        "EMAIL": escape(account["email"]),
        "PHONE": escape(account["phone"]),
        "CREATED_AT": _format_date(account["created_at"]),
        "BALANCE": _format_money(account["balance"]),
        "ACCOUNT_TYPE": (f'<span class="status-badge">'
                         f'{escape(db.ACCOUNT_TYPES.get(account.get("account_type") or "person", "Покупатель"))}</span>'),
        "UPGRADE_SECTION": _render_upgrade(account),
        "VERIFIED": (
            '<span class="detail-value verified">'
            '<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><path d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/></svg>'
            'Активен</span>'
            if account["is_verified"] else
            '<span class="detail-value">Не верифицирован</span>'
        ),
        "CART_ITEMS": cart_html,
        "ORDERS": orders_html,
        "AUCTION_LOTS": auction_html,
        "MESSAGE": (f'<div class="profile-message">{escape(message)}</div>' if message else ""),
        "ERROR": (f'<div class="profile-error">{escape(error)}</div>' if error else ""),
    }
    try:
        body = templates.render("profile", platform, context)
    except templates.TemplateNotFound as exc:
        log.error("Не найден шаблон: %s", exc)
        return Response.not_found("profile.html не найден")
    return Response.html(body)


# ---------- обработчики ----------

def handle_profile(request: Request) -> Response:
    user = auth.get_current_user(request)
    if not user:
        return Response.redirect("/login")
    message = ""
    order_id = request.query_get("order") or ""
    if order_id.isdigit():
        order = db.get_checkout(user["username"], int(order_id))
        if order:
            message = (f"Заказ №{order['id']} оформлен. "
                       f"Списано {_format_money(int(order['total']))} $")
            etas = [e for e in (_delivery_eta(o) for o in db.get_orders(user["username"], 100)
                                if o.get("checkout_id") == order["id"]) if e]
            if etas:
                message += f". Доставка ожидается до {max(etas).strftime('%d.%m.%Y')}"
    message = {"updated": "Фото профиля обновлено", "removed": "Фото профиля удалено"}.get(
        request.query_get("avatar") or "", message)
    if request.query_get("upgraded"):
        account = db.get_account_full(user["username"]) or {}
        kind = account.get("account_type") or "person"
        if kind in legal.LEGAL_TYPES:
            message = _upgraded_message(kind)
    return _render_page(request, user, message=message)


def handle_settings(request: Request) -> Response:
    user = auth.get_current_user(request)
    if not user:
        return Response.redirect("/login")
    if request.method != "POST":
        return Response.redirect("/profile")

    form = _parse_form(request.body)
    display_name = form.get("display_name", "").strip()
    first_name = form.get("first_name", "").strip()
    last_name = form.get("last_name", "").strip()
    email = form.get("email", "").strip()
    phone = form.get("phone", "").strip()

    if not display_name:
        return _render_page(request, user, error="Имя не может быть пустым")

    db.update_account_settings(
        user["username"],
        display_name=display_name,
        first_name=first_name,
        last_name=last_name,
        email=email,
        phone=phone,
    )
    return _render_page(request, user, message="Настройки сохранены")


def handle_password(request: Request) -> Response:
    user = auth.get_current_user(request)
    if not user:
        return Response.redirect("/login")
    if request.method != "POST":
        return Response.redirect("/profile")

    form = _parse_form(request.body)
    current = form.get("current_password", "")
    new = form.get("new_password", "")
    confirm = form.get("confirm_password", "")

    if not current or not new:
        return _render_page(request, user, error="Заполните все поля пароля")
    if new != confirm:
        return _render_page(request, user, error="Новые пароли не совпадают")
    if len(new) < 6:
        return _render_page(request, user, error="Новый пароль слишком короткий (минимум 6)")

    if not db.change_password(user["username"], current, new):
        return _render_page(request, user, error="Неверный текущий пароль")

    return _render_page(request, user, message="Пароль обновлён")


def handle_delete(request: Request) -> Response:
    user = auth.get_current_user(request)
    if not user:
        return Response.redirect("/login")
    if request.method != "POST":
        return Response.redirect("/profile")

    form = _parse_form(request.body)
    password = form.get("confirm_password", "")
    if not password:
        return _render_page(request, user, error="Введите пароль для подтверждения")

    if db.verify_account(user["username"], password) is None:
        return _render_page(request, user, error="Неверный пароль")

    if db.leading_lots(user["username"]):
        return _render_page(request, user, error=(
            "Вы лидируете в торгах на аукционе — удалить аккаунт можно после их окончания"))

    db.delete_account(user["username"])
    auth.logout(request)
    response = Response.redirect("/login")
    response.cookies.append(auth.clear_cookie_header())
    return response


def handle_upgrade(request: Request) -> Response:
    """Старый адрес формы статуса. Статус теперь оформляется только с документами
    на /seller_register, поэтому и GET, и POST ведут туда."""
    if not auth.get_current_user(request):
        return Response.redirect("/login")
    return Response.redirect(PATH_SELLER, status=303)


def _json(payload: dict, status: int = 200) -> Response:
    return Response(status=status, headers={"Content-Type": "application/json; charset=utf-8"},
                    body=json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def handle_seller_register(request: Request) -> Response:
    """Страница регистрации продавца: GET — мастер, POST (multipart с документами) —
    сохранить статус и заявку для модератора (ответ JSON)."""
    user = auth.get_current_user(request)
    if request.method != "POST":
        if not user:
            return Response.redirect("/login")
        account = db.get_account_full(user["username"])
        if account is None:
            return Response.redirect("/login")
        current = account.get("account_type") or "person"
        prefill = {
            "entity": current if current in legal.LEGAL_TYPES else "",
            "full_name": account.get("full_name") or " ".join(
                x for x in (account.get("last_name"), account.get("first_name")) if x),
            "inn": account.get("inn") or "",
            "phone": account.get("phone") or "",
            "email": account.get("email") or "",
            "company_name": account.get("company_name") or "",
            "ogrn": account.get("ogrn") or "",
            "kpp": account.get("kpp") or "",
        }
        # "</" не должен закрыть <script> раньше времени
        data = json.dumps(prefill, ensure_ascii=False).replace("</", "<\\/")
        try:
            body = templates.render("seller_register", detect(request), {
                "SELLER_PREFILL": f"<script>window.SELLER_PREFILL = {data};</script>",
            })
        except templates.TemplateNotFound as exc:
            log.error("Не найден шаблон: %s", exc)
            return Response.not_found("seller_register.html не найден")
        return Response.html(body)

    if not user:
        return _json({"ok": False, "error": "Войдите в аккаунт", "redirect": "/login"}, 401)
    content_type = request.header("content-type")
    try:
        if multipart.is_multipart(content_type):
            form, files = multipart.parse(request.body, content_type)
        else:
            form, files = _parse_form(request.body), []
    except ValueError as exc:
        log.warning("seller_register: испорченная форма от %s: %s", user["username"], exc)
        return _json({"ok": False, "error": "Форма пришла повреждённой, отправьте ещё раз"}, 400)
    err, _kind = _apply_upgrade(user["username"], form, files)
    if err:
        return _json({"ok": False, "error": err}, 400)
    return _json({"ok": True, "redirect": f"{PATH}?upgraded=1#seller-status"})


def handle_avatar_upload(request: Request) -> Response:
    """POST /profile/avatar: загрузить (поле photo) или удалить (remove=1) фото профиля."""
    user = auth.get_current_user(request)
    if not user:
        return Response.redirect("/login")
    if request.method != "POST":
        return Response.redirect(PATH)
    content_type = request.header("content-type")
    if not multipart.is_multipart(content_type):
        if _parse_form(request.body).get("remove") == "1":
            db.clear_avatar(user["username"])
            return Response.redirect(f"{PATH}?avatar=removed", status=303)
        return _render_page(request, user, error="Выберите файл с фото")
    try:
        _fields, files = multipart.parse(request.body, content_type)
    except ValueError:
        return _render_page(request, user, error="Не удалось прочитать файл — попробуйте ещё раз")
    photo = next((f for f in files if f.field == "photo" and f.data), None)
    if photo is None:
        return _render_page(request, user, error="Выберите файл с фото")
    if len(photo.data) > db.AVATAR_MAX_BYTES:
        return _render_page(request, user, error="Фото больше 5 МБ — выберите файл поменьше")
    found = seller_docs.sniff(photo.data)
    if found is None or not found[0].startswith("image/"):
        return _render_page(request, user, error="Нужен файл JPG или PNG")
    db.set_avatar(user["username"], photo.data, found[1])
    return Response.redirect(f"{PATH}?avatar=updated", status=303)


def handle_avatar(request: Request) -> Response:
    """GET /profile/avatar?u=<логин>: фото профиля (публично, для комментариев)."""
    username = request.query_get("u") or ""
    path = db.get_avatar_path(username) if username else None
    if path is None:
        raise errors.HTTPError(404, "Фото не найдено")
    content_type = "image/png" if path.suffix == ".png" else "image/jpeg"
    return Response(status=200, body=path.read_bytes(), headers={
        "Content-Type": content_type,
        "Cache-Control": "public, max-age=86400",
        "X-Content-Type-Options": "nosniff",
    })


def _avatar_route(request: Request) -> Response:
    return handle_avatar_upload(request) if request.method == "POST" else handle_avatar(request)


register(PATH, handle_profile)
register(PATH_AVATAR, _avatar_route)
register(PATH_SETTINGS, handle_settings)
register(PATH_PASSWORD, handle_password)
register(PATH_DELETE, handle_delete)
register(PATH_UPGRADE, handle_upgrade)
register(PATH_SELLER, handle_seller_register)
