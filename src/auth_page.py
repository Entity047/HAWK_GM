"""Общая страница «Вход / Регистрация» (шаблон login.html).

/login и /register отдают один шаблон: разница только в открытой вкладке.
Маркеры:
    <!-- AUTH_TAB -->         login | register
    <!-- LOGIN_HIDDEN -->     " hidden" для неактивной вкладки (работает и без JS)
    <!-- REGISTER_HIDDEN -->
    <!-- ERROR -->            ошибка входа
    <!-- REG_ERROR -->        ошибка регистрации
    <!-- AUTH_STATE -->       JSON для восстановления полей формы (без паролей)
"""

from __future__ import annotations

import json
import logging
from html import escape

from src import templates
from src.platform import detect
from src.request import Request
from src.response import Response

log = logging.getLogger("hawk.auth_page")


def _json_for_script(data: dict) -> str:
    text = json.dumps(data, ensure_ascii=False)
    return (text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
                .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def render(request: Request, tab: str = "login", *, login_error: str = "", reg_error: str = "",
           values: dict[str, str] | None = None, account_type: str = "person",
           login_username: str = "", status: int = 200) -> Response:
    tab = "register" if tab == "register" else "login"
    state = {
        "tab": tab,
        "type": account_type,
        "values": values or {},
        "login_username": login_username,
    }
    context = {
        "AUTH_TAB": tab,
        "LOGIN_HIDDEN": " hidden" if tab == "register" else "",
        "REGISTER_HIDDEN": " hidden" if tab == "login" else "",
        "ERROR": f'<div class="login-error" role="alert">{escape(login_error)}</div>' if login_error else "",
        "REG_ERROR": f'<div class="login-error" role="alert">{escape(reg_error)}</div>' if reg_error else "",
        "AUTH_STATE": _json_for_script(state),
    }
    try:
        body = templates.render("login", detect(request), context)
    except templates.TemplateNotFound as exc:
        log.error("Не найден шаблон: %s", exc)
        return Response.not_found("login.html не найден")
    return Response.html(body, status=status)
