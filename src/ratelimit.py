"""Простой ограничитель частоты запросов (скользящее окно, в памяти процесса).

Превышение лимита сервер превращает в страницу 429 с заголовком Retry-After.
"""

from __future__ import annotations

import threading
import time
from collections import deque

# (максимум запросов, окно в секундах)
GENERAL_LIMIT = (300, 60)        # любой запрос с одного IP
AUTH_LIMIT = (20, 300)           # POST /login и POST /register с одного IP
CHECKOUT_LIMIT = (20, 60)        # POST /checkout с одного IP
TOPUP_LIMIT = (20, 60)           # POST /topup с одного IP
SELLER_LIMIT = (10, 600)         # POST /seller_register (заявки с файлами) с одного IP
PRODUCT_LIMIT = (30, 600)        # POST /product/create (товары с фото) с одного IP
COMMENT_LIMIT = (20, 60)         # POST /product/comment с одного IP
BID_LIMIT = (60, 60)             # POST /auction/bid с одного IP
LOT_LIMIT = (30, 600)            # POST /auction/create (лоты с фото) с одного IP

_AUTH_PATHS = {"/login", "/register"}

_lock = threading.Lock()
_hits: dict[tuple[str, str], deque[float]] = {}
_MAX_KEYS = 10_000


def _bucket(method: str, path: str) -> tuple[str, tuple[int, int]] | None:
    if method == "POST" and path in _AUTH_PATHS:
        return "auth", AUTH_LIMIT
    if method == "POST" and path == "/checkout":
        return "checkout", CHECKOUT_LIMIT
    if method == "POST" and path == "/topup":
        return "topup", TOPUP_LIMIT
    if method == "POST" and path == "/seller_register":
        return "seller", SELLER_LIMIT
    if method == "POST" and path == "/product/create":
        return "product", PRODUCT_LIMIT
    if method == "POST" and path == "/product/comment":
        return "comment", COMMENT_LIMIT
    if method == "POST" and path == "/auction/bid":
        return "bid", BID_LIMIT
    if method == "POST" and path == "/auction/create":
        return "lot", LOT_LIMIT
    return None


def _hit(key: tuple[str, str], limit: tuple[int, int], now: float) -> int:
    """Учесть запрос. Вернуть 0, если можно, иначе — через сколько секунд повторить."""
    max_hits, window = limit
    queue = _hits.setdefault(key, deque())
    while queue and now - queue[0] >= window:
        queue.popleft()
    if len(queue) >= max_hits:
        return max(1, int(window - (now - queue[0])) + 1)
    queue.append(now)
    return 0


def check(ip: str, method: str, path: str) -> int:
    """0 — запрос разрешён; иначе число секунд для Retry-After."""
    now = time.monotonic()
    with _lock:
        if len(_hits) > _MAX_KEYS:
            _hits.clear()
        retry = _hit((ip, "all"), GENERAL_LIMIT, now)
        if retry:
            return retry
        special = _bucket(method, path)
        if special is not None:
            name, limit = special
            return _hit((ip, name), limit, now)
    return 0


def reset() -> None:
    """Сбросить счётчики (для тестов)."""
    with _lock:
        _hits.clear()
