"""Товары продавцов: создание, «Мои товары», фото и документы товара.

/product/create                 — перенаправляет на форму своего типа
/product/create/self|ip|ooo     — мастер создания (create_item_self / _EP / _OOO.html)
POST /product/create            — сохранить товар (multipart: поля + photo + doc_<id>), ответ JSON
/my_products                    — список своих товаров; POST /my_products/delete — снять с продажи
/product/image?id=N             — фото товара (публично, пока товар в продаже)
/product/doc?id=N               — документ товара (продавцу и модераторам)

Создавать товары могут только подтверждённые продавцы (db.can_sell). Товар сразу
появляется в магазине: документы продавца уже проверены при регистрации.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from urllib.parse import parse_qs, quote

from src import auth, db, errors, multipart, templates
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register
from src.seller_docs import MAX_FILE_BYTES, MAX_TOTAL_BYTES, sniff

log = logging.getLogger("hawk.products")

PATH_CREATE = "/product/create"
PATH_MY = "/my_products"
PATH_MY_DELETE = "/my_products/delete"
PATH_IMAGE = "/product/image"
PATH_DOC = "/product/doc"

# Тип аккаунта -> (адрес формы, шаблон). На страницах ИП называется 'ip'.
FORMS = {
    "self": ("self", "create_item_self"),
    "ep": ("ip", "create_item_EP"),
    "ooo": ("ooo", "create_item_OOO"),
}

CATEGORIES = {
    "electronics": "Электроника",
    "computers": "Компьютеры и комплектующие",
    "wearables": "Носимая электроника",
    "accessories": "Аксессуары",
    "clothing": "Одежда и обувь",
    "cosmetics": "Косметика и парфюмерия",
    "other": "Другое",
}

MAX_PHOTOS = 5


@dataclass(frozen=True)
class ProductDoc:
    id: str
    name: str
    required: bool
    max_files: int


_COMMON = (
    ("certificate", "Сертификат / декларация соответствия", 5),
    ("refusal", "Отказное письмо", 1),
    ("chestny_znak", "Регистрация в «Честный знак»", 1),
    ("manual", "Руководство по эксплуатации / инструкция", 3),
)

# Совпадает с DOCS на страницах create_item_*.html
PRODUCT_DOCS: dict[str, tuple[ProductDoc, ...]] = {
    "self": tuple(ProductDoc(i, n, False, m) for i, n, m in _COMMON),
    "ep": tuple(ProductDoc(i, n, i == "certificate", m) for i, n, m in _COMMON),
    "ooo": (
        ProductDoc("certificate", "Сертификат / декларация соответствия", True, 5),
        ProductDoc("power_of_attorney", "Доверенность на подписанта", False, 1),
        *(ProductDoc(i, n, False, m) for i, n, m in _COMMON[1:]),
    ),
}


@dataclass
class CheckedFile:
    original_name: str
    content_type: str
    ext: str
    data: bytes
    doc_id: str = ""


def _json(payload: dict, status: int = 200) -> Response:
    return Response(status=status, headers={"Content-Type": "application/json; charset=utf-8"},
                    body=json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _seller(request: Request) -> tuple[dict | None, dict | None, Response | None]:
    """(user, account, ответ-отказ). Отказ: не вошёл — на /login, не продавец — 403."""
    user = auth.get_current_user(request)
    if not user:
        return None, None, Response.redirect("/login")
    account = db.get_account_full(user["username"])
    if account is None:
        return None, None, Response.redirect("/login")
    return user, account, None


def _forbid_reason(account: dict) -> str:
    if account.get("account_type") not in db.SELLER_TYPES:
        return "Создавать товары могут только продавцы. Оформите статус в профиле."
    return "Создавать товары можно после проверки документов продавца модератором."


def _int(value: str, low: int, high: int) -> int | None:
    value = (value or "").strip()
    if not value.isdigit():
        return None
    number = int(value)
    return number if low <= number <= high else None


def _check_fields(form: dict[str, str]) -> tuple[str, dict]:
    name = form.get("name", "").strip()
    category = form.get("category", "")
    tagline = form.get("tagline", "").strip()
    description = form.get("description", "").strip()
    if not name or len(name) > 120:
        return "Название: от 1 до 120 символов", {}
    if category not in CATEGORIES:
        return "Выберите категорию", {}
    price = _int(form.get("price", ""), 1, 1_000_000)
    if price is None:
        return "Цена: целое число от 1 до 1 000 000 $", {}
    old_raw = form.get("old_price", "").strip()
    old_price = None
    if old_raw and old_raw != "0":
        old_price = _int(old_raw, 1, 1_000_000)
        if old_price is None or old_price <= price:
            return "Старая цена должна быть больше текущей", {}
    limit = _int(form.get("limit", ""), 1, 10_000)
    if limit is None:
        return "Количество в наличии: от 1 до 10 000 шт.", {}
    if not tagline or len(tagline) > 200:
        return "Краткое описание: от 1 до 200 символов", {}
    if not description or len(description) > 2000:
        return "Описание: от 1 до 2000 символов", {}
    return "", {"name": name, "category": CATEGORIES[category], "tagline": tagline,
                "description": description, "price": price, "old_price": old_price,
                "limit_qty": limit}


def _check_files(kind: str, files: list[multipart.UploadedFile]
                 ) -> tuple[str, list[CheckedFile], list[CheckedFile]]:
    rules = {d.id: d for d in PRODUCT_DOCS[kind]}
    if sum(len(f.data) for f in files) > MAX_TOTAL_BYTES:
        return "Файлы вместе больше 50 МБ — уменьшите фото и сканы", [], []
    photos: list[CheckedFile] = []
    docs: list[CheckedFile] = []
    counts: dict[str, int] = {}
    for f in files:
        label = f.filename or "без имени"
        if not f.data:
            return f"Файл «{label}» пустой", [], []
        if len(f.data) > MAX_FILE_BYTES:
            return f"Файл «{label}» больше 20 МБ", [], []
        found = sniff(f.data)
        name = (f.filename or "file").replace("/", "_").replace("\\", "_")[:150]
        if f.field == "photo":
            if found is None or found[0] == "application/pdf":
                return f"Фото «{label}» должно быть JPG или PNG", [], []
            photos.append(CheckedFile(name, found[0], found[1], f.data))
            continue
        doc_id = f.field[4:] if f.field.startswith("doc_") else ""
        rule = rules.get(doc_id)
        if rule is None:
            return f"Файл «{label}» не относится ни к одному документу", [], []
        if found is None:
            return f"Файл «{label}» не похож на JPG, PNG или PDF", [], []
        counts[doc_id] = counts.get(doc_id, 0) + 1
        if counts[doc_id] > rule.max_files:
            return f"«{rule.name}»: не больше {rule.max_files} файл(ов)", [], []
        docs.append(CheckedFile(name, found[0], found[1], f.data, doc_id))
    if not photos:
        return "Загрузите хотя бы одно фото товара", [], []
    if len(photos) > MAX_PHOTOS:
        return f"Не больше {MAX_PHOTOS} фото", [], []
    missing = [r.name for r in rules.values() if r.required and not counts.get(r.id)]
    if missing:
        return "Загрузите обязательные документы: " + ", ".join(missing), [], []
    return "", photos, docs


# ---------- обработчики ----------

def handle_create_redirect(request: Request) -> Response:
    """GET /product/create — на форму своего типа; POST — сохранить товар."""
    if request.method == "POST":
        return _handle_create_post(request)
    user, account, deny = _seller(request)
    if deny:
        return deny
    if not db.can_sell(account):
        raise errors.HTTPError(403, _forbid_reason(account))
    return Response.redirect(f"{PATH_CREATE}/{FORMS[account['account_type']][0]}")


def _make_form_handler(slug: str):
    def handler(request: Request) -> Response:
        user, account, deny = _seller(request)
        if deny:
            return deny
        if not db.can_sell(account):
            raise errors.HTTPError(403, _forbid_reason(account))
        own_slug, page = FORMS[account["account_type"]]
        if own_slug != slug:
            return Response.redirect(f"{PATH_CREATE}/{own_slug}")
        return Response.html(templates.load(page, detect(request)))
    return handler


def _handle_create_post(request: Request) -> Response:
    user = auth.get_current_user(request)
    if not user:
        return _json({"ok": False, "error": "Войдите в аккаунт", "redirect": "/login"}, 401)
    account = db.get_account_full(user["username"])
    if not db.can_sell(account):
        return _json({"ok": False, "error": _forbid_reason(account or {})}, 403)
    content_type = request.header("content-type")
    if not multipart.is_multipart(content_type):
        return _json({"ok": False, "error": "Форма должна отправляться с файлами"}, 400)
    try:
        form, files = multipart.parse(request.body, content_type)
    except ValueError as exc:
        log.warning("product/create: испорченная форма от %s: %s", user["username"], exc)
        return _json({"ok": False, "error": "Форма пришла повреждённой, отправьте ещё раз"}, 400)

    err, data = _check_fields(form)
    if not err:
        err, photos, docs = _check_files(account["account_type"], files)
    if err:
        return _json({"ok": False, "error": err}, 400)
    product_id = db.create_product(user["username"], data, photos, docs)
    return _json({"ok": True, "id": product_id,
                  "redirect": f"{PATH_MY}?created={product_id}"})


def handle_my_products(request: Request) -> Response:
    user, account, deny = _seller(request)
    if deny:
        return deny
    if account.get("account_type") not in db.SELLER_TYPES:
        raise errors.HTTPError(403, _forbid_reason(account))
    products = []
    for p in db.get_seller_products(user["username"]):
        products.append({
            "id": p["id"], "name": p["name"], "category": p["category"], "price": p["price"],
            "image": p["image"] or "", "created": _format_date(p["created_at"]),
            "status": "rejected" if p["status"] == "removed" else "published",
            "reason": p.get("removed_reason") or "", "left": p["limit_qty"],
            "inStock": bool(p["in_stock"]),
            "sold": p["sold"], "docs": p["doc_count"], "url": f"/product?id={p['id']}",
        })
    created = request.query_get("created") or ""
    payload = {
        "products": products,
        "canCreate": db.can_sell(account),
        "blockedReason": "" if db.can_sell(account) else _forbid_reason(account),
        "created": int(created) if created.isdigit() else None,
    }
    data = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    body = templates.render("my_products", detect(request), {
        "SELLER_TYPE": FORMS[account["account_type"]][0],
        "MY_PRODUCTS": f"<script>window.MY_PRODUCTS = {data};</script>",
    })
    return Response.html(body)


def handle_my_delete(request: Request) -> Response:
    user = auth.get_current_user(request)
    if not user:
        return _json({"ok": False, "error": "Войдите в аккаунт", "redirect": "/login"}, 401)
    if request.method != "POST":
        return Response.redirect(PATH_MY)
    parsed = parse_qs(request.body.decode("utf-8", errors="replace"))
    raw = (parsed.get("id") or [""])[0]
    if not raw.isdigit() or not db.delete_product(user["username"], int(raw)):
        return _json({"ok": False, "error": "Товар не найден"}, 404)
    return _json({"ok": True})


def _send_file(item: dict, download: bool = False) -> Response:
    try:
        data = item["path"].read_bytes()
    except FileNotFoundError:
        log.error("Файл товара №%s пропал с диска: %s", item["id"], item["path"])
        raise errors.HTTPError(404, "Файл не найден на сервере")
    mode = "attachment" if download else "inline"
    return Response(status=200, body=data, headers={
        "Content-Type": item["content_type"],
        "Content-Disposition": f"{mode}; filename*=UTF-8''{quote(item['original_name'])}",
        "X-Content-Type-Options": "nosniff",
    })


def handle_image(request: Request) -> Response:
    raw = request.query_get("id") or ""
    item = db.get_product_file(int(raw)) if raw.isdigit() else None
    if item is None or item["kind"] != "photo":
        raise errors.HTTPError(404, "Фото не найдено")
    if item["status"] != "published":
        user = auth.get_current_user(request)
        name = user["username"] if user else None
        if name != item["seller"] and not db.is_moderator(name):
            raise errors.HTTPError(404, "Фото не найдено")
    response = _send_file(item)
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


def handle_doc(request: Request) -> Response:
    user = auth.get_current_user(request)
    if not user:
        return Response.redirect("/login")
    raw = request.query_get("id") or ""
    item = db.get_product_file(int(raw)) if raw.isdigit() else None
    if item is None or item["kind"] != "doc":
        raise errors.HTTPError(404, "Документ не найден")
    if user["username"] != item["seller"] and not db.is_moderator(user["username"]):
        raise errors.HTTPError(403, "Документ доступен только продавцу и модераторам")
    response = _send_file(item, download=request.query_get("download") == "1")
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _format_date(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        y, m, d = iso.split("T")[0].split("-")
        return f"{d}.{m}.{y}"
    except ValueError:
        return iso


register(PATH_CREATE, handle_create_redirect)
for _kind, (_slug, _page) in FORMS.items():
    register(f"{PATH_CREATE}/{_slug}", _make_form_handler(_slug))
register(PATH_MY, handle_my_products)
register(PATH_MY_DELETE, handle_my_delete)
register(PATH_IMAGE, handle_image)
register(PATH_DOC, handle_doc)
