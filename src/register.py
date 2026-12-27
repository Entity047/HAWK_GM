"""Регистрация (/register) — вкладка на странице входа.

Регистрируется только покупатель (физлицо): логин, пароль, имя и почта по
желанию. Статус самозанятого, ИП или ООО оформляется позже в профиле
(/profile/upgrade, src/profile.py).
"""

from __future__ import annotations

import logging
import re
from urllib.parse import parse_qs

from src import auth, auth_page, db
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.register")

PATH = "/register"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Поля, которые можно вернуть в форму после ошибки (пароли — никогда).
_KEEP_FIELDS = ("username", "display_name", "email")


def _render(request: Request, error: str = "", status: int = 200,
            form: dict[str, str] | None = None) -> Response:
    form = form or {}
    values = {k: form[k] for k in _KEEP_FIELDS if form.get(k)}
    return auth_page.render(request, "register", reg_error=error, values=values,
                            account_type="person", status=status)


def handler(request: Request) -> Response:
    if auth.get_current_user(request):
        return Response.redirect("/profile")

    if request.method == "GET":
        return _render(request)

    if request.method != "POST":
        return Response.text("Method Not Allowed", status=405)

    parsed = parse_qs(request.body.decode("utf-8", errors="replace"), keep_blank_values=True)
    form = {k: (v[0] if v else "").strip() for k, v in parsed.items()}
    # Пароли не обрезаем: пробелы в пароле допустимы.
    password = (parsed.get("password", [""])[0] or "")
    confirm = (parsed.get("confirm", [""])[0] or "")

    if form.get("account_type", "person") != "person":
        return _render(request, status=400, form=form,
                       error="При регистрации доступен только аккаунт покупателя. "
                             "Статус самозанятого, ИП или ООО оформляется в профиле.")

    email = form.get("email", "")
    if email and (len(email) > 120 or not _EMAIL_RE.match(email)):
        return _render(request, error="Почта указана неверно", status=400, form=form)

    if password != confirm:
        return _render(request, error="Пароли не совпадают", status=400, form=form)

    username = form.get("username", "")
    ok, err = db.create_account(
        username=username,
        password=password,
        display_name=form.get("display_name", "")[:64],
        email=email,
        account_type="person",
    )
    if not ok:
        return _render(request, error=err, status=400, form=form)

    sid = auth.login(username, password, ip=request.client_ip or None)
    if not sid:
        return Response.redirect("/login")

    log.info("Регистрация: %s (покупатель)", username)
    response = Response.redirect("/about_us")
    response.cookies.append(auth.set_cookie_header(sid))
    return response


register(PATH, handler)
