"""Оформление заказа (/checkout).

GET  — страница оформления: товары из корзины, данные получателя, способ получения.
POST — проверка формы, списание баланса (товары + доставка), заказ, очистка корзины.
После успешной оплаты — переход в профиль с номером заказа.
"""

from __future__ import annotations

import logging
from datetime import date
from html import escape
from urllib.parse import parse_qs

from src import auth, db, legal, templates
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register
from src.shopping_cart import flash

log = logging.getLogger("hawk.checkout")

PATH = "/checkout"

# Способы получения: код -> (название, описание, цена, значок, доп. CSS-класс)
DELIVERY: dict[str, tuple[str, str, int, str, str]] = {
    "pickup": ("Самовывоз из терминала", "Сектор 7, Новый Вавилон · с 09:00 до 21:00", 0, "🏢", ""),
    "courier": ("Курьерская доставка", "По городу в течение 24 часов", 350, "🚚", ""),
    "cargo": ("Крупногабарит", "Спецтранспорт с грузчиками · 1–3 дня", 1200, "🏗️", " big-cargo"),
}
LEGAL_TYPES = {"ep", "ooo"}


def _format_money(amount: int) -> str:
    return f"{amount:,}".replace(",", " ")


def _plural_items(n: int) -> str:
    m10, m100 = n % 10, n % 100
    if m10 == 1 and m100 != 11:
        return f"{n} товар"
    if 2 <= m10 <= 4 and not 12 <= m100 <= 14:
        return f"{n} товара"
    return f"{n} товаров"


def _parse_form(body: bytes) -> dict[str, str]:
    parsed = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {k: (v[0] if v else "").strip() for k, v in parsed.items()}


# ---------- куски HTML ----------

def _input(name: str, label: str, value: str = "", *, required: bool = False,
           type_: str = "text", placeholder: str = "", extra: str = "", full: bool = False,
           readonly: bool = False) -> str:
    req = ' <span class="req">*</span>' if required else ""
    attrs = f' name="{name}" form="checkout-form"' if name and not readonly else ""
    attrs += " required" if required and not readonly else ""
    attrs += " readonly" if readonly else ""
    cls = "input-group full" if full else "input-group"
    return (
        f'<div class="{cls}">\n<label>{escape(label)}{req}</label>\n'
        f'<input type="{type_}"{attrs} value="{escape(value)}" '
        f'placeholder="{escape(placeholder)}"{extra}>\n</div>'
    )


def _recipient_section(account: dict, form: dict[str, str]) -> str:
    kind = account.get("account_type") or "person"
    full_name = account.get("full_name") or " ".join(
        p for p in (account.get("last_name", ""), account.get("first_name", "")) if p
    )
    recipient = form.get("recipient", full_name)
    phone = form.get("phone", account.get("phone", ""))

    if kind in LEGAL_TYPES:
        title = "ООО" if kind == "ooo" else "ИП"
        company = account.get("company_name") or account.get("display_name", "")
        fields = [
            _input("", "Покупатель", company if kind == "ooo" else f"ИП {full_name}", readonly=True, full=True),
            _input("", "ИНН", account.get("inn", ""), readonly=True),
            _input("", "КПП" if kind == "ooo" else "ОГРНИП",
                   account.get("kpp" if kind == "ooo" else "ogrn", ""), readonly=True),
            _input("recipient", "Контактное лицо", recipient, required=True, placeholder="Иванов Иван",
                   extra=' autocomplete="name"'),
            _input("phone", "Телефон", phone, required=True, type_="tel",
                   placeholder="+7 (999) 123-45-67", extra=' autocomplete="tel"'),
        ]
        return (
            '<div class="checkout-section">\n'
            f'<div class="section-title">Реквизиты покупателя <span class="section-hint">{title}</span></div>\n'
            '<div class="form-grid">\n' + "\n".join(fields) + "\n</div>\n</div>"
        )

    hint = "Самозанятый" if kind == "self" else "Физлицо"
    fields = [
        _input("recipient", "Фамилия и имя", recipient, required=True, placeholder="Иванов Иван",
               extra=' autocomplete="name"'),
        _input("phone", "Телефон", phone, required=True, type_="tel",
               placeholder="+7 (999) 123-45-67", extra=' autocomplete="tel"'),
        _input("passport", "Серия и номер паспорта", form.get("passport", ""), required=True,
               placeholder="12 34 567890", extra=' inputmode="numeric" autocomplete="off"'),
        _input("passport_issuer", "Кем выдан", form.get("passport_issuer", ""), placeholder="ОВД Сектора 7"),
        _input("passport_date", "Дата выдачи", form.get("passport_date", ""), type_="date",
               extra=f' max="{date.today().isoformat()}"'),
        _input("passport_code", "Код подразделения", form.get("passport_code", ""), placeholder="770-001",
               extra=' pattern="\\d{3}-?\\d{3}" inputmode="numeric"'),
    ]
    return (
        '<div class="checkout-section">\n'
        f'<div class="section-title">Документы получателя <span class="section-hint">{hint}</span></div>\n'
        '<div class="form-grid">\n' + "\n".join(fields) + "\n</div>\n</div>"
    )


def _delivery_section(form: dict[str, str]) -> str:
    selected = form.get("delivery", "pickup")
    if selected not in DELIVERY:
        selected = "pickup"
    options = []
    for code, (name, desc, cost, icon, cls) in DELIVERY.items():
        checked = selected == code
        price = '<div class="delivery-price free">Бесплатно</div>' if not cost else \
            f'<div class="delivery-price">{_format_money(cost)} $</div>'
        tag = ' <span class="tag">от 100 кг</span>' if code == "cargo" else ""
        options.append(
            f'<label class="delivery-option{cls}{" selected" if checked else ""}" data-type="{code}" data-cost="{cost}">\n'
            f'<input type="radio" name="delivery" value="{code}" form="checkout-form"{" checked" if checked else ""}>\n'
            f'<div class="delivery-icon">{icon}</div>\n<div class="delivery-content">\n'
            f'<div class="delivery-name">{escape(name)}{tag}</div>\n'
            f'<div class="delivery-desc">{escape(desc)}</div>\n{price}\n</div>\n</label>'
        )
    need_address = selected != "pickup"
    dis = "" if need_address else " disabled"
    address = (
        f'<div class="address-wrapper{" active" if need_address else ""}" id="addressWrapper">\n'
        '<div class="address-box">\n'
        + _input("city", "Сектор / Город", form.get("city", ""), required=True,
                 placeholder="Сектор 7, Новый Вавилон", full=True, extra=dis)
        + "\n"
        + _input("street", "Улица", form.get("street", ""), required=True, placeholder="Улица Свободы", extra=dis)
        + "\n"
        + _input("house", "Дом / Квартира", form.get("house", ""), required=True, placeholder="д. 42, кв. 13",
                 extra=dis)
        + "\n</div>\n</div>"
    )
    return (
        '<div class="checkout-section shipping">\n<div class="section-title">Способ получения</div>\n'
        '<div class="delivery-list" id="delivery-list">\n' + "\n".join(options) + "\n</div>\n"
        + address + "\n</div>"
    )


def _order_items(items: list[dict]) -> str:
    if not items:
        return '<div class="order-empty">Корзина пуста</div>'
    parts = []
    for item in items:
        parts.append(
            '<div class="order-item">\n'
            f'<div class="order-item-img" style="background-image:url(\'{escape(item["image"])}\');"></div>\n'
            '<div class="order-item-info">\n'
            f'<div class="order-item-name">{escape(item["name"])}</div>\n'
            f'<div class="order-item-qty">{int(item["qty"])} шт. · {_format_money(int(item["price"]))} $ / шт.</div>\n'
            '</div>\n'
            f'<div class="order-item-price">{_format_money(int(item["line_total"]))} $</div>\n'
            '</div>'
        )
    return "\n".join(parts)


# ---------- страница ----------

def _render_page(request: Request, user: dict, form: dict[str, str] | None = None,
                 error: str = "", status: int = 200) -> Response:
    form = form or {}
    platform = detect(request)
    account = db.get_account_full(user["username"])
    if account is None:
        return Response.redirect("/login")
    totals = db.cart_totals(user["username"])
    items = totals["items"]
    if not items:
        return Response.redirect("/shopping_cart")

    goods = int(totals["total"])
    balance = int(account["balance"])
    delivery_code = form.get("delivery", "pickup")
    delivery_cost = DELIVERY.get(delivery_code, DELIVERY["pickup"])[2]
    problem = db.cart_problems(items)

    if error:
        msg = flash("error", error)
    elif problem:
        msg = flash("warn", problem)
    elif balance < goods:
        msg = flash("warn", f"Недостаточно средств: не хватает {_format_money(goods - balance)} $")
    else:
        msg = ""
    blocked = bool(problem) or balance < goods

    context = {
        "CHECKOUT_MESSAGE": msg,
        "RECIPIENT_SECTION": _recipient_section(account, form),
        "DELIVERY_SECTION": _delivery_section(form),
        "ORDER_COUNT": _plural_items(int(totals["qty"])),
        "ORDER_ITEMS": _order_items(items),
        "SUMMARY_QTY": str(int(totals["qty"])),
        "SUMMARY_SUBTOTAL": f"{_format_money(int(totals.get('full', goods)))} $",
        "SUMMARY_DISCOUNT": (f"−{_format_money(int(totals['discount']))} $"
                             if totals["discount"] else "0 $"),
        "SUMMARY_DELIVERY": f"{_format_money(delivery_cost)} $" if delivery_cost else "Бесплатно",
        "GOODS_TOTAL": str(goods),
        "SUMMARY_TOTAL": _format_money(goods + delivery_cost),
        "BALANCE": _format_money(balance),
        "PLACE_DISABLED": " disabled" if blocked else "",
    }
    try:
        body = templates.render("checkout", platform, context)
    except templates.TemplateNotFound as exc:
        log.error("Не найден шаблон: %s", exc)
        return Response.not_found("checkout.html не найден")
    except ValueError as exc:
        log.error("Ошибка рендера checkout: %s", exc)
        return Response.server_error(str(exc))
    return Response.html(body, status=status)


def _validate(account: dict, form: dict[str, str]) -> tuple[str, dict[str, str]]:
    """Проверить форму. Вернуть (ошибка, details для заказа)."""
    kind = account.get("account_type") or "person"
    recipient, err = legal.check_person_name(form.get("recipient", ""),
                                             "контактное лицо" if kind in LEGAL_TYPES else "фамилию и имя")
    if err:
        return err, {}
    phone, err = legal.check_phone(form.get("phone", ""))
    if err:
        return err, {}

    if kind in LEGAL_TYPES:
        document = f"ИНН {account.get('inn', '')}"
    else:
        passport, err = legal.check_passport(form.get("passport", ""))
        if err:
            return err, {}
        raw_date = form.get("passport_date", "")
        if raw_date:
            try:
                issued = date.fromisoformat(raw_date)
            except ValueError:
                return "Дата выдачи паспорта указана неверно", {}
            if issued > date.today():
                return "Дата выдачи паспорта не может быть в будущем", {}
        code = form.get("passport_code", "").replace("-", "")
        if code and (not code.isdigit() or len(code) != 6):
            return "Код подразделения — 6 цифр, например 770-001", {}
        document = legal.mask_passport(passport)

    delivery = form.get("delivery", "pickup")
    if delivery not in DELIVERY:
        return "Выберите способ получения", {}
    address = ""
    if delivery != "pickup":
        parts = [form.get("city", ""), form.get("street", ""), form.get("house", "")]
        if any(len(p) < 2 for p in parts):
            return "Для доставки заполните город, улицу и дом", {}
        if any(len(p) > 150 for p in parts):
            return "Адрес слишком длинный", {}
        address = ", ".join(parts)

    return "", {"recipient": recipient, "phone": phone, "document": document,
                "address": address, "delivery": delivery}


def handler(request: Request) -> Response:
    user, redirect = auth.require_user(request)
    if redirect is not None:
        return redirect

    if request.method == "GET":
        return _render_page(request, user)
    if request.method != "POST":
        return Response.text("Method Not Allowed", status=405)

    account = db.get_account_full(user["username"])
    if account is None:
        return Response.redirect("/login")
    if not db.get_cart(user["username"]):
        return Response.redirect("/shopping_cart")

    form = _parse_form(request.body)
    error, details = _validate(account, form)
    if error:
        return _render_page(request, user, form, error=error, status=400)

    delivery = details.pop("delivery")
    ok, message, total = db.checkout_cart(
        user["username"],
        delivery_type=delivery,
        delivery_cost=DELIVERY[delivery][2],
        details=details,
    )
    if not ok:
        return _render_page(request, user, form, error=message, status=409 if total else 400)

    log.info("Заказ №%s оформлен: %s на %d", message, user["username"], total)
    return Response.redirect(f"/profile?order={message}", status=303)


register(PATH, handler)
