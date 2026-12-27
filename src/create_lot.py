"""Создание лота аукциона администрацией (/auction/create, шаблон create_lot.html).

GET  /auction/create  — мастер создания лота (только db.ADMINS)
POST /auction/create  — multipart: поля лота + photo (1–5 фото JPG/PNG), ответ JSON

Документы на товар не запрашиваются — лот выставляет администрация.
Время начала/окончания приходит из браузера в ISO (UTC).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from src import auth, db, errors, multipart, templates
from src.platform import detect
from src.product_create import CATEGORIES, MAX_PHOTOS, CheckedFile
from src.request import Request
from src.response import Response
from src.router import register
from src.seller_docs import MAX_FILE_BYTES, MAX_TOTAL_BYTES, sniff

log = logging.getLogger("hawk.create_lot")

PATH = "/auction/create"

CONDITIONS = {"new": "Новый", "like_new": "Как новый", "used": "Б/у", "refurbished": "Восстановленный"}
MAX_PRICE = 1_000_000
MAX_AHEAD = timedelta(days=60)


def _json(payload: dict, status: int = 200) -> Response:
    return Response(status=status, headers={"Content-Type": "application/json; charset=utf-8"},
                    body=json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _int(value: str, low: int, high: int, *, optional: bool = False) -> int | None | bool:
    """Число в [low, high]; для optional пустое/0 -> None; ошибка -> False."""
    value = (value or "").strip()
    if optional and value in ("", "0"):
        return None
    if not value.isdigit():
        return False
    number = int(value)
    return number if low <= number <= high else False


def check_fields(form: dict[str, str], now: datetime | None = None) -> tuple[str, dict]:
    now = now or datetime.now(timezone.utc)
    name = form.get("name", "").strip()
    tagline = form.get("tagline", "").strip()
    description = form.get("description", "").strip()
    category = form.get("category", "")
    condition = form.get("condition", "")
    if not name or len(name) > 120:
        return "Название: от 1 до 120 символов", {}
    if category not in CATEGORIES:
        return "Выберите категорию", {}
    if condition not in CONDITIONS:
        return "Выберите состояние товара", {}
    if not tagline or len(tagline) > 200:
        return "Краткое описание: от 1 до 200 символов", {}
    if not description or len(description) > 2000:
        return "Описание: от 1 до 2000 символов", {}
    start = _int(form.get("start_price", ""), 1, MAX_PRICE)
    if start is False:
        return "Стартовая цена: целое число от 1 до 1 000 000 $", {}
    step = _int(form.get("bid_step", ""), 1, 100_000)
    if step is False:
        return "Шаг ставки: от 1 до 100 000 $", {}
    buyout = _int(form.get("buyout_price", ""), 1, MAX_PRICE, optional=True)
    if buyout is False or (buyout is not None and buyout <= start):
        return "Блиц-цена должна быть больше стартовой (или оставьте поле пустым)", {}
    reserve = _int(form.get("reserve_price", ""), 1, MAX_PRICE, optional=True)
    if reserve is False or (reserve is not None and reserve < start):
        return "Резервная цена не может быть меньше стартовой", {}
    if reserve is not None and buyout is not None and reserve > buyout:
        return "Резервная цена не может быть больше блиц-цены", {}
    limit = _int(form.get("limit", ""), 1, 10)
    if limit is False:
        return "Лимит на пользователя: от 1 до 10", {}
    starts = db.parse_time(form.get("start_time", ""))
    ends = db.parse_time(form.get("end_time", ""))
    if starts is None or ends is None:
        return "Укажите начало и окончание торгов", {}
    if starts < now - timedelta(minutes=5):
        starts = now  # «начало в прошлом» = начать сразу
    if ends <= starts:
        return "Окончание торгов должно быть позже начала", {}
    if ends - starts < timedelta(minutes=5):
        return "Торги должны длиться хотя бы 5 минут", {}
    if ends - now > MAX_AHEAD:
        return "Окончание торгов — не позже чем через 60 дней", {}
    return "", {
        "name": name, "category": CATEGORIES[category], "condition": condition,
        "tagline": tagline, "description": description, "start_price": start,
        "bid_step": step, "buyout_price": buyout, "reserve_price": reserve,
        "user_limit": limit, "starts_at": max(starts, now), "ends_at": ends,
    }


def check_photos(files: list[multipart.UploadedFile]) -> tuple[str, list[CheckedFile]]:
    if sum(len(f.data) for f in files) > MAX_TOTAL_BYTES:
        return "Фото вместе больше 50 МБ", []
    photos: list[CheckedFile] = []
    for f in files:
        if f.field != "photo":
            continue
        label = f.filename or "без имени"
        if not f.data:
            return f"Файл «{label}» пустой", []
        if len(f.data) > MAX_FILE_BYTES:
            return f"Фото «{label}» больше 20 МБ", []
        found = sniff(f.data)
        if found is None or found[0] == "application/pdf":
            return f"Фото «{label}» должно быть JPG или PNG", []
        name = (f.filename or "photo").replace("/", "_").replace("\\", "_")[:150]
        photos.append(CheckedFile(name, found[0], found[1], f.data))
    if not photos:
        return "Загрузите хотя бы одно фото лота", []
    if len(photos) > MAX_PHOTOS:
        return f"Не больше {MAX_PHOTOS} фото", []
    return "", photos


def handler(request: Request) -> Response:
    user = auth.get_current_user(request)
    if request.method == "POST":
        if not user:
            return _json({"ok": False, "error": "Войдите в аккаунт", "redirect": "/login"}, 401)
        if not db.is_admin(user["username"]):
            return _json({"ok": False, "error": "Создавать лоты может только администрация"}, 403)
        content_type = request.header("content-type")
        if not multipart.is_multipart(content_type):
            return _json({"ok": False, "error": "Форма должна отправляться с файлами"}, 400)
        try:
            form, files = multipart.parse(request.body, content_type)
        except ValueError as exc:
            log.warning("auction/create: испорченная форма от %s: %s", user["username"], exc)
            return _json({"ok": False, "error": "Форма пришла повреждённой, отправьте ещё раз"}, 400)
        err, data = check_fields(form)
        photos: list[CheckedFile] = []
        if not err:
            err, photos = check_photos(files)
        if err:
            return _json({"ok": False, "error": err}, 400)
        lot_id = db.create_lot(user["username"], data, photos)
        return _json({"ok": True, "id": lot_id, "redirect": f"/auction?created={lot_id}#lot-{lot_id}"})

    if not user:
        return Response.redirect("/login")
    if not db.is_admin(user["username"]):
        raise errors.HTTPError(403, "Создавать лоты аукциона может только администрация")
    return Response.html(templates.load("create_lot", detect(request)))


register(PATH, handler)
