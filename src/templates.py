"""Загрузка и рендер HTML из html_global/ или html_mobile/."""

from __future__ import annotations

from html import escape
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_GLOBAL_DIR = _ROOT / "html_global"
_MOBILE_DIR = _ROOT / "html_mobile"

HOT_RELOAD = True

_cache: dict[tuple[str, str], bytes] = {}


class TemplateNotFound(FileNotFoundError):
    pass


def _read(page: str, platform: str) -> bytes:
    if platform not in ("global", "mobile"):
        raise ValueError(f"Неизвестная платформа: {platform!r}")

    key = (page, platform)
    if not HOT_RELOAD and key in _cache:
        return _cache[key]

    directories = (_MOBILE_DIR, _GLOBAL_DIR) if platform == "mobile" else (_GLOBAL_DIR, _MOBILE_DIR)
    for directory in directories:
        try:
            data = (directory / f"{page}.html").read_bytes()
        except FileNotFoundError:
            continue
        if not HOT_RELOAD:
            _cache[key] = data
        return data

    raise TemplateNotFound(f"{page}.html отсутствует в html_global и html_mobile")


def load(page: str, platform: str) -> bytes:
    """Прочитать <page>.html как байты (без подстановок)."""
    return _read(page, platform)


def render(page: str, platform: str, context: dict[str, str]) -> bytes:
    """Прочитать HTML и подставить маркеры вида <!-- NAME --> из context."""
    data = _read(page, platform).decode("utf-8")
    for marker, value in context.items():
        token = f"<!-- {marker} -->"
        if token not in data:
            raise ValueError(f"В шаблоне {page}.html нет маркера {token!r}")
        data = data.replace(token, value)
    return data.encode("utf-8")


def render_products(products: list[dict]) -> str:
    """Мелкие карточки товаров (для about_us) — ссылки на страницу товара."""
    parts: list[str] = []
    for p in products:
        pid = int(p["id"])
        name = escape(p["name"])
        category = escape(p["category"])
        tagline = escape(p["tagline"])
        image = escape(p["image"])
        parts.append(
            f'''
                <a class="small-card" href="/product?id={pid}" title="Открыть страницу товара">
                    <div class="small-card-img" style="background-image: url('{image}');"></div>
                    <div class="small-card-info">
                        <div class="small-card-name">{name}</div>
                        <div class="small-card-role">{category}</div>
                        <div class="small-card-quote">{tagline}</div>
                    </div>
                </a>'''
        )
    return "\n".join(parts)


def _format_money(amount: int | None) -> str:
    if amount is None:
        return ""
    return f"{amount:,}".replace(",", " ")


def _js_safe(text: str) -> str:
    """Экранировать строку для вставки в JS-строку внутри атрибута onclick."""
    return (
        text.replace("\\", "\\\\")
            .replace("'", "\\'")
            .replace("\r", " ")
            .replace("\n", " ")
    )


_CART_ICON = (
    '<svg viewBox="0 0 24 24" style="width:16px;height:16px;fill:currentColor;">'
    '<path d="M7 18c-1.1 0-1.99.9-1.99 2S5.9 22 7 22s2-.9 2-2-.9-2-2-2zM1 2v2h2l3.6 7.59-1.35 2.45c-.16.28-.25.61-.25.96 0 1.1.9 2 2 2h12v-2H7.42c-.14 0-.25-.11-.25-.25l.03-.12L8.1 13h7.45c.75 0 1.41-.41 1.75-1.03l3.58-6.49c.08-.14.12-.31.12-.48 0-.55-.45-1-1-1H5.21l-.94-2H1zm16 16c-1.1 0-1.99.9-1.99 2s.89 2 1.99 2 2-.9 2-2-.9-2-2-2z"/>'
    "</svg>"
)

_COIN_ICON = (
    '<svg class="coin-icon" viewBox="0 0 24 24">'
    '<path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm0 18c-4.41 0-8-3.59-8-8s3.59-8 8-8 8 3.59 8 8-3.59 8-8 8zm.31-8.86c-1.77-.45-2.34-.94-2.34-1.67 0-.84.79-1.43 2.1-1.43 1.38 0 1.9.66 1.94 1.64h1.71c-.05-1.34-.87-2.57-2.49-2.97V5H10.9v1.69c-1.51.32-2.72 1.3-2.72 2.81 0 1.79 1.49 2.69 3.66 3.21 1.95.46 2.34 1.15 2.34 1.87 0 .53-.39 1.39-2.1 1.39-1.6 0-2.23-.72-2.32-1.64H8.04c.1 1.7 1.36 2.66 2.86 2.97V19h2.34v-1.67c1.52-.29 2.72-1.16 2.73-2.77-.01-2.2-1.9-2.96-3.66-3.42z"/>'
    "</svg>"
)


def render_cart_controls(pid: int, in_stock: bool, in_cart: int, limit: int = 0) -> str:
    """Кнопки «В корзину» / «− N +» карточки магазина.

    Всё лежит в .cart-slot фиксированной высоты, поэтому смена кнопки на
    счётчик не сдвигает карточку. Формы работают и без JS; со скриптом
    страница отправляет их через fetch и подменяет только этот блок.
    """
    if not in_stock:
        inner = '<button class="btn-cart sold-out" type="button" disabled>Нет в наличии</button>'
    elif in_cart > 0:
        at_limit = limit > 0 and in_cart >= limit
        inner = f'''
                            <div class="qty-control">
                                <form method="POST" action="/cart/remove" class="cart-form">
                                    <input type="hidden" name="product_id" value="{pid}">
                                    <input type="hidden" name="next" value="/marketplace">
                                    <button class="btn-cart qty-btn-market" type="submit" aria-label="Убрать одну штуку">−</button>
                                </form>
                                <span class="qty-value-market" aria-live="polite">{in_cart}</span>
                                <form method="POST" action="/cart/add" class="cart-form">
                                    <input type="hidden" name="product_id" value="{pid}">
                                    <input type="hidden" name="next" value="/marketplace">
                                    <button class="btn-cart qty-btn-market" type="submit" aria-label="Добавить ещё одну"{' disabled title="Больше нет в наличии"' if at_limit else ''}>+</button>
                                </form>
                            </div>'''
    else:
        inner = f'''
                            <form method="POST" action="/cart/add" class="cart-form">
                                <input type="hidden" name="product_id" value="{pid}">
                                <input type="hidden" name="next" value="/marketplace">
                                <button class="btn-cart" type="submit">{_CART_ICON} В корзину</button>
                            </form>'''
    return f'<div class="cart-slot" data-id="{pid}">{inner}\n                        </div>'


def stock_label(p: dict) -> str:
    """«Осталось: N шт.» / «Нет в наличии» — limit_qty хранит остаток товара."""
    if not p.get("in_stock"):
        return "Нет в наличии"
    left = int(p.get("limit_qty") or 0)
    return f"Осталось: {left} шт." if left else "В наличии"


def render_product_cards(products: list[dict], cart_qty: dict[int, int] | None = None) -> str:
    """Карточки товаров для сетки .product-grid (PC и mobile marketplace)."""
    cart_qty = cart_qty or {}
    parts: list[str] = []
    for p in products:
        pid = int(p["id"])
        name = escape(p["name"])
        image = escape(p["image"])
        description = escape(p["description"] or "")
        category = escape(p["category"] or "")
        tags = escape(p["tags"] or "")

        price = _format_money(p["price"])
        old_price = _format_money(p.get("old_price"))
        in_cart = int(cart_qty.get(pid, 0))
        in_stock = bool(p.get("in_stock"))

        discount_badge = (
            f'<span class="badge-discount">{escape(p["discount"])}</span>'
            if p.get("discount") else ""
        )
        if p.get("is_hit"):
            hit_label = "Хит" if p.get("old_price") else "Новинка"
            hit_badge = f'<span class="badge-hit">{hit_label}</span>'
        else:
            hit_badge = ""

        old_price_html = (
            f'<span class="price-old">{old_price} $</span>' if old_price else ""
        )

        search_data = f"{name.lower()} {category.lower()} {tags.lower()}"
        sale_flag = "1" if p.get("discount") else "0"
        old_price_attr = int(p["old_price"]) if p.get("old_price") else 0

        cart_controls = render_cart_controls(pid, in_stock, in_cart, int(p.get("limit_qty") or 0))

        parts.append(
            f'''
                <article class="product-card"
                         data-id="{pid}"
                         data-title="{name}"
                         data-category="{category}"
                         data-price="{int(p['price'])}"
                         data-old-price="{old_price_attr}"
                         data-rating="{p['rating']}"
                         data-sale="{sale_flag}"
                         data-search="{escape(search_data)}"
                         data-description="{description or escape(p.get("tagline") or "")}"
                         data-reviews="{p["reviews"]}"
                         data-limit="{p["limit_qty"]}"
                         data-in-stock="{1 if in_stock else 0}"
                         tabindex="0" title="Показать описание">
                    <div class="product-card-media" style="background-image: url('{image}');">
                        {discount_badge}
                        {hit_badge}
                    </div>
                    <div class="product-card-body">
                        <div class="product-price-row">
                            <span class="price-current">
                                {_COIN_ICON}
                                {price}<small>$</small>
                            </span>
                            {old_price_html}
                        </div>
                        <a class="product-card-title product-card-link" href="#description">{name}</a>
                        <div class="product-rating"><span class="star">★</span> {p["rating"]} <span class="reviews">({p["reviews"]})</span></div>
                        <span class="product-limit-tag">{stock_label(p)}</span>
                        {cart_controls}
                    </div>
                </article>'''
        )
    return "\n".join(parts)


def render_cart_items(items: list[dict]) -> str:
    """Строки корзины (.cart-item.product-item) с серверными формами qty."""
    if not items:
        return ""

    parts: list[str] = []
    for item in items:
        pid = int(item["product_id"])
        name = escape(item["name"])
        image = escape(item["image"])
        qty = int(item["qty"])
        price = int(item["price"])
        line = int(item["line_total"])
        limit = int(item.get("limit_qty") or 99) or 99
        old_price = int(item["old_price"]) if item.get("old_price") else 0
        price_fmt = _format_money(line)
        in_stock = bool(item.get("in_stock", True))
        stock_note = (
            "" if in_stock else
            '<div class="cart-item-limit" style="color:#dc2626;font-weight:700;">Нет в наличии</div>'
        )
        inc_disabled = " disabled" if qty >= limit or not in_stock else ""

        parts.append(
            f'''
<div class="cart-item product-item" data-id="{pid}" data-price="{price}" data-old-price="{old_price}" data-limit="{limit}">
<div class="cart-item-body">
<div class="cart-item-main">
<div class="cart-item-img" style="background-image:url('{image}');"></div>
<div class="cart-item-info">
<div class="cart-item-title">{name}</div>
<div class="cart-item-sku">ID: {pid}</div>
<div class="cart-item-limit">{"Осталось: " + str(limit) + " шт." if in_stock and limit != 99 else ""}</div>
{stock_note}
</div>
</div>
<div class="cart-item-side">
<div class="cart-item-price">{price_fmt}<small>$</small></div>
<div class="qty-control">
<form method="POST" action="/cart/remove" style="margin:0;">
<input type="hidden" name="product_id" value="{pid}">
<input type="hidden" name="next" value="/shopping_cart">
<button class="qty-btn" data-action="dec" type="submit"{' disabled' if qty <= 1 else ''}>−</button>
</form>
<div class="qty-value">{qty}</div>
<form method="POST" action="/cart/add" style="margin:0;">
<input type="hidden" name="product_id" value="{pid}">
<input type="hidden" name="next" value="/shopping_cart">
<button class="qty-btn" data-action="inc" type="submit"{inc_disabled}>+</button>
</form>
</div>
<form method="POST" action="/cart/delete" style="margin:0;">
<input type="hidden" name="product_id" value="{pid}">
<input type="hidden" name="next" value="/shopping_cart">
<button class="btn-remove" type="submit">
<svg viewBox="0 0 24 24"><path d="M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12zM19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z"/></svg>
Удалить
</button>
</form>
</div>
</div>
</div>'''
        )
    return "\n".join(parts)


def clear_cache() -> None:
    _cache.clear()
