"""Статические файлы витрины: /static/products/<имя>.jpg (фото товаров HAWK).

Маршрутизатор знает только точные пути, поэтому каждый файл из static/products
регистрируется отдельно при импорте модуля.
"""

from __future__ import annotations

from pathlib import Path

from src.request import Request
from src.response import Response
from src.router import register

_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = _ROOT / "static"

_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def _make_handler(path: Path, content_type: str):
    def handler(request: Request) -> Response:
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return Response.not_found("Файл не найден")
        return Response(status=200, body=data, headers={
            "Content-Type": content_type,
            "Cache-Control": "public, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        })
    return handler


def register_all() -> None:
    if not STATIC_DIR.is_dir():
        return
    for path in sorted(STATIC_DIR.rglob("*")):
        content_type = _TYPES.get(path.suffix.lower())
        if path.is_file() and content_type:
            url = "/static/" + path.relative_to(STATIC_DIR).as_posix()
            register(url, _make_handler(path, content_type))


register_all()
