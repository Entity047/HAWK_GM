"""Страница входа (/login) и выход (/logout)."""

from __future__ import annotations

import logging
from urllib.parse import parse_qs
from src import auth, auth_page
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.login")

PATH = "/login"
PATH_LOGOUT = "/logout"


def _render_login(request: Request, error: str = "", status: int = 200, username: str = "") -> Response:
    return auth_page.render(request, "login", login_error=error, login_username=username, status=status)


def handle_login(request: Request) -> Response:
    if request.method == "GET":
        if auth.get_current_user(request):
            return Response.redirect("/profile")
        return _render_login(request)

    if request.method == "POST":
        form = parse_qs(request.body.decode("utf-8", errors="replace"), keep_blank_values=True)
        username = (form.get("username", [""])[0] or "").strip()
        password = form.get("password", [""])[0] or ""

        if not username or not password:
            return _render_login(request, error="Заполните логин и пароль", status=400, username=username)

        try:
            sid = auth.login(username, password, ip=request.client_ip or None)
        except auth.Banned as exc:
            return _render_login(request, error=f"Аккаунт заблокирован модератором. Причина: {exc.reason}",
                                 status=403, username=username)
        if not sid:
            return _render_login(request, error="Неверный логин или пароль", status=401, username=username)

        log.info("Вход: %s", username)
        response = Response.redirect("/profile")
        response.cookies.append(auth.set_cookie_header(sid))
        return response

    return Response.text("Method Not Allowed", status=405)


def handle_logout(request: Request) -> Response:
    auth.logout(request)
    response = Response.redirect("/login")
    response.cookies.append(auth.clear_cookie_header())
    return response


register(PATH, handle_login)
register(PATH_LOGOUT, handle_logout)