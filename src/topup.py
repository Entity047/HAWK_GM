"""Пополнение баланса (/topup): способы оплаты через банки + тестовый банк Hawk-Corp.

Реальные банки (СБП, карты, приложения банков, международные переводы)
показаны в списке, но платёжный шлюз к ним ещё не подключён: такой запрос
отклоняется с пояснением. Hawk-Corp — дополнительная тестовая опция:
сумма сразу зачисляется на баланс, операция пишется в таблицу topups (users.db).
"""

from __future__ import annotations

import logging
from html import escape
from urllib.parse import parse_qs

from src import auth, db, templates
from src.balance import format_money
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.topup")

PATH = "/topup"
BANK_NAME = "Hawk-Corp"
TEST_METHOD = "hawk-corp"

# key: (группа, значок, цвет фона, цвет значка, название, подпись, комиссия %, подключён)
METHODS: dict[str, tuple[str, str, str, str, str, str, float, bool]] = {
    "sbp":      ("fast", "⚡", "#dbeafe", "#2563eb", "СБП", "Мгновенно · 0%", 0, False),
    "mir":      ("fast", "МИР", "#dcfce7", "#16a34a", "Карта МИР", "РФ-банки · 0%", 0, False),
    "unionpay": ("fast", "UP", "#fef3c7", "#b45309", "UnionPay", "За рубежом · 0.5%", 0.5, False),
    "sber":     ("banks", "С", "#dcfce7", "#16a34a", "Сбер", "0%", 0, False),
    "tbank":    ("banks", "Т", "#fef3c7", "#b45309", "Т-Банк", "0%", 0, False),
    "alfa":     ("banks", "А", "#fee2e2", "#dc2626", "Альфа", "0%", 0, False),
    "vtb":      ("banks", "В", "#dbeafe", "#1d4ed8", "ВТБ", "0%", 0, False),
    "paypal":   ("intl", "P", "#dbeafe", "#1e40af", "PayPal", "USD · 2.9%", 2.9, False),
    "wise":     ("intl", "W", "#dcfce7", "#15803d", "Wise", "USD / EUR · 1%", 1.0, False),
    "swift":    ("intl", "$", "#f1f5f9", "#334155", "SWIFT", "Банк. перевод · 1.5%", 1.5, False),
    TEST_METHOD: ("test", "HC", "#0f172a", "#ffffff", "Hawk-Corp", "Мгновенно · 0% · без реального списания", 0, True),
}

_GROUPS = (
    ("fast", "Быстрые переводы · Россия", ""),
    ("banks", "Через приложение банка", ""),
    ("intl", "International", ""),
    ("test", "Тестовый банк", " single"),
)


def _methods_html(selected: str) -> str:
    """Карточки способов оплаты, сгруппированные как в макете «Система платежей»."""
    if selected not in METHODS:
        selected = "sbp"
    parts: list[str] = []
    for group, title, extra_cls in _GROUPS:
        parts.append(f'<div class="method-group-label">{title}</div>')
        parts.append(f'<div class="method-list{extra_cls}">')
        for key, (g, icon, bg, fg, name, sub, fee, connected) in METHODS.items():
            if g != group:
                continue
            badge = '<span class="test-badge">ТЕСТ</span>' if key == TEST_METHOD else ""
            parts.append(
                f'<label class="method-card" data-fee="{fee}" data-connected="{1 if connected else 0}" data-name="{escape(name)}">'
                f'<input type="radio" name="bank" value="{key}"{" checked" if key == selected else ""}>'
                f'<div class="method-icon" style="background:{bg};color:{fg}">{escape(icon)}</div>'
                f'<div class="method-text"><div class="method-name">{escape(name)}{badge}</div>'
                f'<div class="method-fee">{escape(sub)}</div></div>'
                '</label>'
            )
        parts.append('</div>')
    return "\n".join(parts)
MIN_AMOUNT = 1
MAX_AMOUNT = 1_000_000


def _format_date(iso: str) -> str:
    try:
        date_part, time_part = iso.split("T")
        y, m, d = date_part.split("-")
        return f"{d}.{m}.{y} {time_part[:5]}"
    except Exception:
        return iso


def _history_html(rows: list[dict]) -> str:
    if not rows:
        return '<div class="history-empty">Пополнений пока не было</div>'
    parts = []
    for r in rows:
        parts.append(
            '<div class="history-row">'
            f'<div><div class="history-bank">{escape(r["bank"])} · {escape(r["reference"])}</div>'
            f'<div class="history-date">{_format_date(r["created_at"])} UTC</div></div>'
            f'<div class="history-amount">+{format_money(int(r["amount"]))} $</div>'
            '</div>'
        )
    return "\n".join(parts)


def _render(request: Request, user: dict, *, message: str = "", error: str = "",
            amount: str = "", method: str = "sbp", status: int = 200) -> Response:
    balance = db.get_balance(user["username"])
    if balance is None:
        return Response.redirect("/login")
    flash = ""
    if error:
        flash = f'<div class="flash error" role="alert">{escape(error)}</div>'
    elif message:
        flash = f'<div class="flash ok" role="status">{escape(message)}</div>'
    context = {
        "BALANCE": format_money(balance),
        "TOPUP_MESSAGE": flash,
        "TOPUP_AMOUNT": escape(amount),
        "TOPUP_HISTORY": _history_html(db.get_topups(user["username"])),
        "PAYMENT_METHODS": _methods_html(method),
    }
    try:
        body = templates.render("topup", detect(request), context)
    except templates.TemplateNotFound as exc:
        log.error("Не найден шаблон: %s", exc)
        return Response.not_found("topup.html не найден")
    return Response.html(body, status=status)


def handler(request: Request) -> Response:
    user, redirect = auth.require_user(request)
    if redirect is not None:
        return redirect

    if request.method == "GET":
        message = ""
        done = request.query_get("done") or ""
        if done.isdigit():
            op = db.get_topup(user["username"], int(done))
            if op:
                message = (f"Банк {op['bank']} подтвердил перевод {op['reference']}: "
                           f"зачислено {format_money(int(op['amount']))} $")
        return _render(request, user, message=message)

    if request.method != "POST":
        return Response.text("Method Not Allowed", status=405)

    parsed = parse_qs(request.body.decode("utf-8", errors="replace"), keep_blank_values=True)
    raw = (parsed.get("amount", [""])[0] or "").strip().replace(" ", "")
    bank = (parsed.get("bank", [""])[0] or "").strip()

    if bank not in METHODS:
        return _render(request, user, error="Выберите способ оплаты", amount=raw, status=400)
    if not raw.isdigit():
        return _render(request, user, error="Введите сумму целым числом", amount=raw,
                       method=bank, status=400)
    amount = int(raw)
    if not MIN_AMOUNT <= amount <= MAX_AMOUNT:
        return _render(request, user, amount=raw, method=bank, status=400,
                       error=f"Сумма должна быть от {MIN_AMOUNT} до {format_money(MAX_AMOUNT)} $")
    name, connected = METHODS[bank][4], METHODS[bank][7]
    if not connected:
        return _render(request, user, amount=raw, method=bank, status=400,
                       error=f"Оплата через «{name}» пока не подключена. "
                             "Для проверки пополнения выберите тестовый банк Hawk-Corp.")

    op, err = db.add_topup(user["username"], amount, BANK_NAME)
    if op is None:
        return _render(request, user, error=err, amount=raw, method=bank, status=400)
    # PRG: после POST — редирект, чтобы обновление страницы не зачисляло повторно.
    return Response.redirect(f"{PATH}?done={op['id']}", status=303)


register(PATH, handler)
