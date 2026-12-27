"""Cookie-сессии HAWK."""

from __future__ import annotations

from src import db
from src.request import Request
from src.response import Response

COOKIE_NAME = "hawk_session"
COOKIE_MAX_AGE = 86400  # сутки


def get_current_user(request: Request) -> dict | None:
    """Вернуть профиль текущего пользователя (или None)."""
    sid = request.cookie(COOKIE_NAME)
    if not sid:
        return None
    session = db.get_session(sid)
    if not session:
        return None
    if db.get_ban(session["username"]):
        # Заблокированный модератором аккаунт сразу теряет доступ.
        db.delete_session(sid)
        return None
    return db.get_account(session["username"])


def require_user(request: Request) -> tuple[dict, Response | None]:
    """Проверить авторизацию.

    Возвращает (user, None), если пользователь есть,
    или ({}, Response.redirect('/login')), если нет.
    """
    user = get_current_user(request)
    if user is None:
        return {}, Response.redirect("/login")
    return user, None


class Banned(Exception):
    """Аккаунт заблокирован модератором; reason — причина для пользователя."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def login(username: str, password: str, ip: str | None = None) -> str | None:
    """Проверить пароль и создать сессию. Вернуть session_id или None.

    Если пароль верный, но аккаунт заблокирован, — исключение Banned.
    """
    account = db.verify_account(username, password)
    if account is None:
        return None
    ban = db.get_ban(account["username"])
    if ban:
        raise Banned(ban["ban_reason"])
    return db.create_session(account["username"], ip)


def logout(request: Request) -> None:
    sid = request.cookie(COOKIE_NAME)
    if sid:
        db.delete_session(sid)


def set_cookie_header(session_id: str) -> str:
    return (
        f"{COOKIE_NAME}={session_id}; Path=/; "
        f"Max-Age={COOKIE_MAX_AGE}; HttpOnly; SameSite=Lax"
    )


def clear_cookie_header() -> str:
    return f"{COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"