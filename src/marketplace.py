"""Страница «Магазин» (/marketplace)."""

from __future__ import annotations

import logging

from src import auth, db, templates
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.marketplace")

PATH = "/marketplace"


def _plural_positions(n: int) -> str:
    m10, m100 = n % 10, n % 100
    if m10 == 1 and m100 != 11:
        word = "позиция"
    elif 2 <= m10 <= 4 and not 12 <= m100 <= 14:
        word = "позиции"
    else:
        word = "позиций"
    return f"{n} {word}"


def handler(request: Request) -> Response:
    platform = detect(request)
    try:
        products = db.get_products(limit=100)
        user = auth.get_current_user(request)
        cart_qty: dict[int, int] = {}
        if user:
            for row in db.get_cart(user["username"]):
                cart_qty[int(row["product_id"])] = int(row["qty"])

        products_html = templates.render_product_cards(products, cart_qty=cart_qty)
        body = templates.render(
            "marketplace",
            platform,
            {
                "PRODUCTS_LIST": products_html,
                "PRODUCTS_COUNT": _plural_positions(len(products)),
            },
        )
    except templates.TemplateNotFound as exc:
        log.error("Не найден шаблон: %s", exc)
        return Response.not_found("marketplace.html не найден")
    except ValueError as exc:
        log.error("Ошибка рендера marketplace: %s", exc)
        return Response.server_error(str(exc))
    return Response.html(body)


register(PATH, handler)
