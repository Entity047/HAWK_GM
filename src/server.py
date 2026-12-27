"""HTTP-слой: сырой TCP-сокет + ручной парсинг/сборка HTTP/1.1."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from src import balance, errors, platform, ratelimit, router, templates
from src.request import Request
from src.response import Response

log = logging.getLogger("hawk.server")

_MAX_REQUEST_BYTES = 2 * 1024 * 1024  # 2 МиБ
# Маршруты с загрузкой файлов: POST сюда может быть больше (документы продавца — до 50 МБ).
_UPLOAD_LIMITS = {"/seller_register": 52 * 1024 * 1024, "/product/create": 52 * 1024 * 1024,
                  "/auction/create": 52 * 1024 * 1024, "/profile/avatar": 6 * 1024 * 1024}
_READ_CHUNK = 64 * 1024
_HEADER_TIMEOUT = 5.0                 # секунд на получение заголовков
_ALLOWED_METHODS = ("GET", "HEAD", "POST")

# Сколько секунд даётся обработчику страницы, дальше — 504.
HANDLER_TIMEOUT = 15.0

# Пока в папке APP лежит файл MAINTENANCE, сайт отвечает 503 (кроме /error/...).
MAINTENANCE_FLAG = Path(__file__).resolve().parent.parent / "MAINTENANCE"


class RequestTooLarge(ValueError):
    pass


async def serve(host: str, port: int) -> None:
    global HANDLER_TIMEOUT
    try:
        import main
        templates.HOT_RELOAD = getattr(main, "DEV_HOT_RELOAD", True)
        HANDLER_TIMEOUT = float(getattr(main, "HANDLER_TIMEOUT", HANDLER_TIMEOUT))
    except Exception:
        pass

    server = await asyncio.start_server(_handle_client, host, port)
    addrs = ", ".join(str(sock.getsockname()) for sock in server.sockets or [])
    log.info("Сервер слушает: %s", addrs)
    async with server:
        await server.serve_forever()


async def _handle_client(reader: asyncio.StreamReader,
                         writer: asyncio.StreamWriter) -> None:
    peer = writer.get_extra_info("peername")
    client_ip = peer[0] if isinstance(peer, tuple) and peer else ""
    try:
        try:
            raw = await _read_request(reader)
        except RequestTooLarge as exc:
            await _send(writer, errors.render(None, 400, str(exc)))
            return
        except ValueError as exc:
            log.warning("%s — некорректный запрос: %s", peer, exc)
            await _send(writer, errors.render(None, 400, str(exc)))
            return
        if raw is None:
            return
        try:
            request = Request.from_raw(raw)
        except ValueError as exc:
            log.warning("%s — некорректный запрос: %s", peer, exc)
            await _send(writer, errors.render(None, 400, "Некорректная строка запроса"))
            return
        request.client_ip = client_ip

        log.info("%s  %s %s", peer, request.method, request.path)
        try:
            response = await asyncio.wait_for(
                asyncio.to_thread(_dispatch, request), timeout=HANDLER_TIMEOUT
            )
        except asyncio.TimeoutError:
            log.error("%s — обработчик %s не ответил за %.0f с", peer, request.path, HANDLER_TIMEOUT)
            response = platform.apply_layout(
                request,
                errors.render(request, 504, "Сервер не успел подготовить страницу. Повторите запрос."),
            )
        await _send(writer, response)

    except asyncio.TimeoutError:
        log.debug("%s — соединение закрыто по таймауту", peer)
    except Exception:
        log.exception("%s — необработанная ошибка", peer)
        try:
            await _send(writer, errors.render(None, 500))
        except Exception:
            pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


def _foreign_origin(request: Request) -> bool:
    """POST пришёл со страницы другого сайта (защита форм от CSRF)."""
    host = request.header("host").lower()
    if not host:
        return False
    for name in ("origin", "referer"):
        value = request.header(name)
        if value:
            if value == "null":
                return True
            return urlsplit(value).netloc.lower() != host
    return False


def _route(request: Request) -> Response:
    """Найти обработчик и превратить любые сбои в нужный код ошибки."""
    if MAINTENANCE_FLAG.exists() and not request.path.startswith(errors.PREVIEW_PREFIX):
        return errors.render(request, 503, "Идут технические работы. Загляните позже.",
                             {"Retry-After": "300"})

    if request.method not in _ALLOWED_METHODS:
        return errors.render(request, 405, f"Метод {request.method} не поддерживается",
                             {"Allow": ", ".join(_ALLOWED_METHODS)})

    retry_after = ratelimit.check(request.client_ip, request.method, request.path)
    if retry_after:
        return errors.render(request, 429, f"Повторите через {retry_after} с",
                             {"Retry-After": str(retry_after)})

    if request.method == "POST" and _foreign_origin(request):
        return errors.render(request, 403, "Форма отправлена с другого сайта")

    handler = router.resolve(request.path)
    if handler is None:
        return errors.render(request, 404)

    try:
        result = handler(request)
    except errors.HTTPError as exc:
        return errors.render(request, exc.status, exc.detail, exc.headers)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc) or "busy" in str(exc):
            log.warning("База занята при %s: %s", request.path, exc)
            return errors.render(request, 503, "База данных занята, повторите через несколько секунд",
                                 {"Retry-After": "5"})
        log.exception("Ошибка БД в обработчике %s", request.path)
        return errors.render(request, 500)
    except Exception:
        log.exception("Ошибка в обработчике %s", request.path)
        return errors.render(request, 500)

    if not isinstance(result, Response):
        log.error("Обработчик %s вернул %r вместо Response", request.path, type(result).__name__)
        return errors.render(request, 502, "Внутренний модуль вернул некорректный ответ")
    return result


def _dispatch(request: Request) -> Response:
    head = request.method == "HEAD"
    if head:
        request.method = "GET"
    response = _route(request)
    if errors.is_plain_error(response):
        response = errors.from_plain(request, response)
    response = balance.inject(request, response)
    if head:
        request.method = "HEAD"
        response.headers["Content-Length"] = str(len(response.body))
        response.body = b""
    return platform.apply_layout(request, response)


async def _send(writer: asyncio.StreamWriter, response: Response) -> None:
    writer.write(response.to_bytes())
    await writer.drain()


def _body_limit(head: bytes) -> int:
    """Максимальный размер запроса для этой строки запроса."""
    method, _, rest = head.split(b"\r\n", 1)[0].partition(b" ")
    if method == b"POST":
        path = urlsplit(rest.partition(b" ")[0].decode("latin-1")).path
        return max(_MAX_REQUEST_BYTES, _UPLOAD_LIMITS.get(path, 0))
    return _MAX_REQUEST_BYTES


async def _read_request(reader: asyncio.StreamReader) -> bytes | None:
    """Прочитать полный HTTP-запрос (заголовки + тело по Content-Length)."""
    buffer = bytearray()

    while b"\r\n\r\n" not in buffer:
        chunk = await asyncio.wait_for(reader.read(_READ_CHUNK), timeout=_HEADER_TIMEOUT)
        if not chunk:
            if not buffer:
                return None
            raise ValueError("Соединение закрыто до конца заголовков")
        buffer.extend(chunk)
        if len(buffer) > _MAX_REQUEST_BYTES:
            raise RequestTooLarge("Слишком большой запрос")

    header_end = buffer.index(b"\r\n\r\n") + 4
    head = bytes(buffer[:header_end])

    content_length = 0
    for line in head.split(b"\r\n")[1:]:
        name, sep, value = line.partition(b":")
        if sep and name.strip().lower() == b"content-length":
            try:
                content_length = int(value.strip())
            except ValueError:
                raise ValueError("Некорректный Content-Length")
            break
    if content_length < 0:
        raise ValueError("Некорректный Content-Length")
    limit = _body_limit(head)
    if header_end + content_length > limit:
        raise RequestTooLarge("Слишком большой запрос")

    while len(buffer) < header_end + content_length:
        chunk = await asyncio.wait_for(reader.read(_READ_CHUNK), timeout=_HEADER_TIMEOUT)
        if not chunk:
            raise ValueError("Соединение закрыто до конца тела")
        buffer.extend(chunk)
        if len(buffer) > limit:
            raise RequestTooLarge("Слишком большой запрос")

    return bytes(buffer[:header_end + content_length])