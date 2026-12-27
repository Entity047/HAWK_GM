"""Баланс пользователя в шапке каждой страницы.

Сервер вызывает inject() для каждого HTML-ответа. Если пользователь вошёл,
в <div class="header-right"> добавляется плашка с балансом из accounts.db.
Страницы, которые уже выводят плашку сами (корзина, аукцион), не трогаются:
значение там подставляет обработчик из того же источника — db.get_balance /
accounts.balance, поэтому баланс везде одинаковый.
"""

from __future__ import annotations

import logging

from src import auth, db
from src.request import Request
from src.response import Response

log = logging.getLogger("hawk.balance")

_HEADER_RIGHT = b'<div class="header-right">'
_MARKER = b'id="header-balance"'

_COIN_SVG = (
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 '
    '10-4.48 10-10S17.52 2 12 2zm0 18c-4.41 0-8-3.59-8-8s3.59-8 8-8 8 3.59 8 8-3.59 8-8 8zm.31-8.86c'
    '-1.77-.45-2.34-.94-2.34-1.67 0-.84.79-1.43 2.1-1.43 1.38 0 1.9.66 1.94 1.64h1.71c-.05-1.34-.87-2.57'
    '-2.49-2.97V5H10.9v1.69c-1.51.32-2.72 1.3-2.72 2.81 0 1.79 1.49 2.69 3.66 3.21 1.95.46 2.34 1.15 '
    '2.34 1.87 0 .53-.39 1.39-2.1 1.39-1.6 0-2.23-.72-2.32-1.64H8.04c.1 1.7 1.36 2.66 2.86 2.97V19h2.34'
    'v-1.67c1.52-.29 2.72-1.16 2.73-2.77-.01-2.2-1.9-2.96-3.66-3.42z"/></svg>'
)

# Общие стили плашки. На узких экранах шаблоны прячут .header-balance —
# здесь плашку возвращаем в компактном виде, чтобы баланс был виден везде.
STYLE = b"""<style id="hawk-balance-style">
header .hawk-balance{display:inline-flex;align-items:center;gap:6px;background:#fff;padding:8px 14px;border-radius:6px;border:1px solid #e2e8f0;font-weight:800;color:#0f172a;font-size:14px;letter-spacing:0;text-transform:none;text-decoration:none;white-space:nowrap;font-variant-numeric:tabular-nums}
header .hawk-balance svg{width:16px;height:16px;fill:#2563eb;flex-shrink:0}
header a.hawk-balance:hover{border-color:#2563eb}
@media (min-width:901px) and (max-width:1180px){header{padding-left:20px !important;padding-right:20px !important}header .nav-links{gap:14px !important;margin-left:6px !important}header .header-left{gap:12px !important}header .header-right{gap:12px !important}header .hawk-balance{padding:6px 10px;font-size:13px}}
@media (max-width:900px){header .header-balance.hawk-balance{display:inline-flex !important;padding:6px 10px;font-size:13px;min-height:36px}header .logo-hawk,header .header-right a,header .mobile-menu summary{white-space:nowrap;overflow-wrap:normal}header .logo-hawk{flex-shrink:0}}
@media (max-width:480px){header .header-balance.hawk-balance{padding:4px 8px;font-size:12px;gap:4px;min-height:32px}header .hawk-balance svg{display:none}header .header-right{gap:6px}}
</style>"""


def format_money(amount: int) -> str:
    return f"{amount:,}".replace(",", " ")


def chip(balance: int) -> str:
    return (
        '<a class="header-balance hawk-balance" href="/topup" title="Баланс · пополнить">'
        f'{_COIN_SVG}<span id="header-balance">{format_money(balance)}</span> $</a>'
    )


def inject(request: Request, response: Response) -> Response:
    if not response.headers.get("Content-Type", "").startswith("text/html"):
        return response
    body = response.body
    if not body or _HEADER_RIGHT not in body:
        return response

    if _MARKER not in body:
        try:
            user = auth.get_current_user(request)
            balance = db.get_balance(user["username"]) if user else None
        except Exception:  # баланс в шапке не должен ронять страницу
            log.exception("Не удалось получить баланс для шапки")
            balance = None
        if balance is None:
            return response
        body = body.replace(_HEADER_RIGHT, _HEADER_RIGHT + chip(balance).encode("utf-8"), 1)

    if b'id="hawk-balance-style"' not in body:
        body = body.replace(b"</head>", STYLE + b"</head>", 1)
    response.body = body
    return response
