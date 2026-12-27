"""Страница корзины (/shopping_cart, /cart)."""

from __future__ import annotations

import logging
from html import escape

from src import auth, db, templates
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.shopping_cart")

PATH = "/shopping_cart"
PATH_ALIAS = "/cart"

# ?notice=<код> после действий с корзиной (тексты только отсюда — без подстановки из URL)
NOTICES: dict[str, tuple[str, str]] = {
    "limit": ("warn", "Больше этого товара нет в наличии"),
    "unavailable": ("warn", "Этого товара сейчас нет в наличии"),
    "missing": ("error", "Товар не найден"),
    "removed": ("ok", "Товар удалён из корзины"),
    "cleared": ("ok", "Корзина очищена"),
}


def _format_money(amount: int) -> str:
    return f"{amount:,}".replace(",", " ")


def _plural_items(n: int) -> str:
    m10, m100 = n % 10, n % 100
    if m10 == 1 and m100 != 11:
        return f"{n} товар"
    if 2 <= m10 <= 4 and not 12 <= m100 <= 14:
        return f"{n} товара"
    return f"{n} товаров"


def flash(kind: str, text: str) -> str:
    """HTML-плашка сообщения (стили .flash-* есть в шаблонах корзины и оформления)."""
    if not text:
        return ""
    return f'<div class="flash flash-{kind}" role="status">{escape(text)}</div>'


def _render(request: Request, message: str = "", error: str = "", status: int = 200) -> Response:
    user, redirect = auth.require_user(request)
    if redirect is not None:
        return redirect

    platform = detect(request)
    account = db.get_account_full(user["username"])
    if account is None:
        return Response.redirect("/login")

    totals = db.cart_totals(user["username"])
    items = totals["items"]
    qty = int(totals["qty"])
    subtotal = int(totals["subtotal"])
    discount = int(totals["discount"])
    full = int(totals.get("full", subtotal + discount))
    total = int(totals["total"])
    balance = int(account["balance"])

    # Почему нельзя оформить — показываем явно, а не просто блокируем кнопку.
    problem = db.cart_problems(items) if items else ""
    lack = total - balance if qty and balance < total else 0

    if error:
        msg_html = flash("error", error)
    elif message:
        msg_html = flash("ok", message)
    elif problem:
        msg_html = flash("warn", problem)
    elif lack:
        msg_html = flash("warn", f"Недостаточно средств: не хватает {_format_money(lack)} $. "
                                 "Пополните баланс или уменьшите заказ.")
    else:
        notice = NOTICES.get(request.query_get("notice") or "")
        msg_html = flash(*notice) if notice else ""

    can_checkout = bool(qty) and not problem and not lack

    context = {
        "CART_MESSAGE": msg_html,
        "BALANCE": _format_money(balance),
        "CART_COUNT": str(qty),
        "CART_SUBTITLE": _plural_items(qty) if qty else "Корзина пуста",
        "PRODUCTS_META": (
            f"{qty} шт. · {_format_money(subtotal)} $" if qty else "0 шт."
        ),
        "CART_ITEMS": templates.render_cart_items(items),
        "LOTS_SECTION": "",
        "SUMMARY_QTY": str(qty),
        "SUMMARY_SUBTOTAL": f"{_format_money(full)} $",
        "SUMMARY_DISCOUNT": f"−{_format_money(discount)} $" if discount else "0 $",
        "SUMMARY_TOTAL": _format_money(total),
        "CHECKOUT_DISABLED": "" if can_checkout else " disabled",
    }

    try:
        body = templates.render("shopping_cart", platform, context)
    except templates.TemplateNotFound as exc:
        log.error("Не найден шаблон: %s", exc)
        return Response.not_found("shopping_cart.html не найден")
    except ValueError as exc:
        log.error("Ошибка рендера shopping_cart: %s", exc)
        return Response.server_error(str(exc))
    return Response.html(body, status=status)


def handler(request: Request) -> Response:
    if request.method != "GET":
        return Response.text("Method Not Allowed", status=405)
    return _render(request)


register(PATH, handler)
register(PATH_ALIAS, handler)
