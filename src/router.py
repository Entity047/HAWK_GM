"""Таблица маршрутов: путь -> обработчик."""

from __future__ import annotations

from typing import Callable

from src.request import Request
from src.response import Response

Handler = Callable[[Request], Response]

_routes: dict[str, Handler] = {}


def register(path: str, handler: Handler) -> None:
    """Зарегистрировать обработчик для точного пути."""
    if not path.startswith("/"):
        raise ValueError(f"Путь должен начинаться с '/': {path!r}")
    _routes[path] = handler


def resolve(path: str) -> Handler | None:
    return _routes.get(path)