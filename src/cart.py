"""Маршруты корзины: add / remove / delete / clear.

Принимают form-data: product_id, next (опциональный редирект).
"""

from __future__ import annotations

import json
import logging
from urllib.parse import parse_qs, urlparse

from src import auth, db, templates
from src.errors import HTTPError
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.cart")

PATH_ADD = "/cart/add"
PATH_REMOVE = "/cart/remove"
PATH_DELETE = "/cart/delete"
PATH_CLEAR = "/cart/clear"

_ALLOWED_NEXT = {"/marketplace", "/shopping_cart", "/cart", "/checkout", "/profile"}


def _parse_form(body: bytes) -> dict[str, str]:
    parsed = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {k: (v[0] if v else "") for k, v in parsed.items()}


def _safe_next(raw: str, fallback: str = "/marketplace") -> str:
    value = (raw or "").strip() or fallback
    path = urlparse(value).path or value
    if path in _ALLOWED_NEXT:
        return "/shopping_cart" if path == "/cart" else path
    return fallback


def _product_id(form: dict[str, str]) -> int:
    try:
        product_id = int(form.get("product_id", "").strip())
    except ValueError:
        raise HTTPError(400, "Некорректный product_id")
    if product_id <= 0:
        raise HTTPError(400, "Некорректный product_id")
    return product_id


def _with_notice(url: str, notice: str) -> str:
    """Короткий код уведомления для страницы корзины (тексты — в shopping_cart.py)."""
    return f"{url}?notice={notice}" if notice else url


# Тексты для ответа fetch-запросу из магазина (страница корзины берёт свои из shopping_cart.py).
_JSON_MESSAGES = {
    "missing": "Товар не найден",
    "unavailable": "Товара нет в наличии",
    "limit": "Больше этого товара нет в наличии",
}


def _wants_json(request: Request) -> bool:
    return "application/json" in request.header("accept")


def _json(data: dict, status: int = 200) -> Response:
    return Response(
        status=status,
        headers={"Content-Type": "application/json; charset=utf-8"},
        body=json.dumps(data, ensure_ascii=False).encode("utf-8"),
    )


def _cart_state(username: str, product: dict | None, product_id: int, notice: str) -> Response:
    """Ответ для магазина: новое количество и готовый HTML блока кнопок."""
    qty = db.get_cart_qty(username, product_id)
    in_stock = bool(product and product.get("in_stock"))
    limit_qty = int((product or {}).get("limit_qty") or 0)
    cart_count = sum(int(row["qty"]) for row in db.get_cart(username))
    return _json({
        "ok": not notice or notice == "limit",
        "product_id": product_id,
        "qty": qty,
        "limit": limit_qty,
        "cart_count": cart_count,
        "notice": notice,
        "message": _JSON_MESSAGES.get(notice, ""),
        "slot_html": templates.render_cart_controls(product_id, in_stock, qty, limit_qty),
    })


def _do_change(request: Request, delta: int) -> Response:
    wants_json = _wants_json(request)
    user = auth.get_current_user(request)
    if user is None:
        if wants_json:
            return _json({"ok": False, "login": "/login", "message": "Войдите, чтобы пользоваться корзиной"}, 401)
        return Response.redirect("/login")

    form = _parse_form(request.body)
    next_url = _safe_next(form.get("next", ""), "/marketplace")
    product_id = _product_id(form)

    def done(notice: str = "") -> Response:
        if wants_json:
            return _cart_state(user["username"], product, product_id, notice)
        return Response.redirect(_with_notice(next_url, notice))

    product = db.get_product(product_id)
    if not product:
        return done("missing")

    current = db.get_cart_qty(user["username"], product_id)
    if delta > 0 and not product.get("in_stock"):
        return done("unavailable")

    new_qty = current + delta
    notice = ""
    limit_qty = int(product.get("limit_qty") or 0)
    if limit_qty > 0 and new_qty > limit_qty:
        new_qty = limit_qty
        notice = "limit"

    db.set_cart_qty(user["username"], product_id, new_qty)
    return done(notice)


def handle_add(request: Request) -> Response:
    if request.method != "POST":
        return Response.redirect("/marketplace")
    return _do_change(request, +1)


def handle_remove(request: Request) -> Response:
    if request.method != "POST":
        return Response.redirect("/marketplace")
    return _do_change(request, -1)


def handle_delete(request: Request) -> Response:
    if request.method != "POST":
        return Response.redirect("/shopping_cart")

    user, redirect = auth.require_user(request)
    if redirect is not None:
        return redirect

    form = _parse_form(request.body)
    next_url = _safe_next(form.get("next", ""), "/shopping_cart")
    product_id = _product_id(form)

    db.remove_from_cart(user["username"], product_id)
    return Response.redirect(_with_notice(next_url, "removed"))


def handle_clear(request: Request) -> Response:
    if request.method != "POST":
        return Response.redirect("/shopping_cart")

    user, redirect = auth.require_user(request)
    if redirect is not None:
        return redirect

    db.clear_cart(user["username"])
    return Response.redirect("/shopping_cart?notice=cleared")


register(PATH_ADD, handle_add)
register(PATH_REMOVE, handle_remove)
register(PATH_DELETE, handle_delete)
register(PATH_CLEAR, handle_clear)
