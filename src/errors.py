"""Страницы ошибок HAWK (400–504).

Любой ответ со статусом >= 400 и текстовым телом сервер заменяет
HTML-страницей из html_global/ или html_mobile/ (<код>.html).
В шаблоне подставляются маркеры:
    <!-- ERROR_ID -->      уникальный номер ошибки (тот же пишется в лог)
    <!-- ERROR_TIME -->    время возникновения
    <!-- ERROR_DETAIL -->  пояснение (может быть пустым)

Обработчик может прервать работу с нужным кодом:
    raise errors.HTTPError(400, "Некорректный product_id")

Откуда берётся каждый код:
    400  испорченный HTTP-запрос, слишком большой запрос, HTTPError(400)
    403  POST-форма отправлена с чужого сайта (Origin/Referer), HTTPError(403)
    404  нет такого адреса
    405  метод не GET/HEAD/POST или обработчик не принимает этот метод
    429  превышен лимит запросов (src/ratelimit.py)
    500  исключение в обработчике
    502  обработчик вернул не Response (сломанный «внутренний шлюз»), HTTPError(502)
    503  режим обслуживания (файл MAINTENANCE в папке APP) или база занята
    504  обработчик не уложился в HANDLER_TIMEOUT (main.py)

Предпросмотр в браузере: /error/400, /error/403 … /error/504.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime
from html import escape

from src import platform, templates
from src.request import Request
from src.response import STATUS_TEXT, Response

log = logging.getLogger("hawk.errors")

# Код -> (машинное имя, заголовок по умолчанию)
ERROR_PAGES: dict[int, tuple[str, str]] = {
    400: ("BAD_REQUEST", "Неверный запрос"),
    403: ("FORBIDDEN", "Доступ запрещён"),
    404: ("NOT_FOUND", "Не найдено"),
    405: ("METHOD_NOT_ALLOWED", "Метод не поддерживается"),
    429: ("TOO_MANY_REQUESTS", "Слишком много запросов"),
    500: ("INTERNAL_SERVER_ERROR", "Ошибка сервера"),
    502: ("BAD_GATEWAY", "Ошибка шлюза"),
    503: ("SERVICE_UNAVAILABLE", "Сервис недоступен"),
    504: ("GATEWAY_TIMEOUT", "Таймаут шлюза"),
}

PREVIEW_PREFIX = "/error/"


class HTTPError(Exception):
    """Исключение, которое сервер превращает в страницу ошибки."""

    def __init__(self, status: int, detail: str = "", headers: dict[str, str] | None = None):
        super().__init__(detail or str(status))
        self.status = status
        self.detail = detail
        self.headers = headers or {}


def _fallback_code(status: int) -> int:
    """Если для кода нет своего шаблона — общий 400 (4xx) или 500 (5xx)."""
    return 500 if status >= 500 else 400


def render(request: Request | None, status: int, detail: str = "",
           headers: dict[str, str] | None = None) -> Response:
    """Собрать HTML-ответ страницы ошибки."""
    error_id = f"HAWK-{status}-{secrets.token_hex(4).upper()}"
    when = datetime.now().strftime("%Y.%m.%d %H:%M:%S")
    path = request.path if request is not None else "-"
    log.warning("%s  %s  %s", error_id, path, detail or ERROR_PAGES.get(status, ("", ""))[1])

    layout = platform.detect(request) if request is not None else "global"
    detail_html = (
        f'<div><span class="tech-label">Детали:</span>{escape(detail)}</div>' if detail else ""
    )
    context = {"ERROR_ID": error_id, "ERROR_TIME": when, "ERROR_DETAIL": detail_html}

    body: bytes | None = None
    pages = [str(status)] if status in ERROR_PAGES else []
    pages.append(str(_fallback_code(status)))
    for page in pages:
        try:
            body = templates.render(page, layout, context)
            break
        except templates.TemplateNotFound:
            continue
        except ValueError:
            # Шаблон без маркеров — отдаём как есть.
            body = templates.load(page, layout)
            break

    if body is None:
        response = Response.text(f"{status} {detail}".strip(), status=status)
        response.headers["X-Error-Page"] = "1"
    else:
        response = Response.html(body, status=status)
    response.headers["X-Error-Id"] = error_id
    response.headers.update(headers or {})
    return response


def is_plain_error(response: Response) -> bool:
    """Текстовый ответ с кодом ошибки, который нужно заменить страницей."""
    return (
        response.status >= 400
        and response.headers.get("Content-Type", "").startswith("text/plain")
        and "X-Error-Page" not in response.headers
    )


def from_plain(request: Request | None, response: Response) -> Response:
    """Заменить текстовый ответ-ошибку страницей, сохранив заголовки и cookie."""
    text = response.body.decode("utf-8", errors="replace").strip()
    # Стандартные фразы ("Not Found") в «Детали» не выводим — там только пояснения.
    if text in {STATUS_TEXT.get(response.status, ""), str(response.status)}:
        text = ""
    extra = {k: v for k, v in response.headers.items()
             if k.lower() not in {"content-type", "content-length"}}
    page = render(request, response.status, text, extra)
    page.cookies.extend(response.cookies)
    return page


def preview_handler(request: Request) -> Response:
    """/error/<код> — посмотреть страницу ошибки в браузере."""
    try:
        code = int(request.path.rsplit("/", 1)[-1])
    except ValueError:
        code = 404
    if code not in ERROR_PAGES:
        code = 404
    return render(request, code, "Предпросмотр страницы ошибки")


def register_preview(status: int) -> None:
    """Зарегистрировать /error/<status> (вызывают модули src/<код>.py)."""
    from src import router

    router.register(f"{PREVIEW_PREFIX}{status}", preview_handler)
