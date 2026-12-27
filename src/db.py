"""Три локальные БД HAWK (SQLite).

data/products.db  — товары
data/users.db     — сессии, корзина, история операций
data/accounts.db  — аккаунты (логин, пароль, профиль, баланс, верификация)

Ленивая инициализация: файлы/схема/сид создаются при первом обращении.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import random
import secrets
import shutil
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("hawk.db")

_ROOT = Path(__file__).resolve().parent.parent
_DATA_DIR = _ROOT / "data"

_PRODUCTS_DB = _DATA_DIR / "products.db"
_USERS_DB = _DATA_DIR / "users.db"
_ACCOUNTS_DB = _DATA_DIR / "accounts.db"
# Документы заявок продавцов: <папка>/<номер заявки>/<файл>
_SELLER_DOCS_DIR = _DATA_DIR / "seller_docs"
# Фото и документы товаров продавцов: <папка>/<id товара>/<файл>
_PRODUCT_FILES_DIR = _DATA_DIR / "product_files"
# Фото лотов аукциона: data/auction_files/<lot_id>/<файл>
_AUCTION_FILES_DIR = _DATA_DIR / "auction_files"
# Фото профиля пользователей: data/avatars/<имя файла>
_AVATARS_DIR = _DATA_DIR / "avatars"

# Заглушка доставки: срок для каждой купленной позиции, дней (включительно)
DELIVERY_DAYS_RANGE = (3, 5)

# Аккаунты, которым открыта модерация продавцов (/moderation).
MODERATORS = frozenset({"Warden"})
# Администрация: создаёт и снимает лоты аукциона (без документов на товар)
ADMINS = MODERATORS

# Стартовый баланс нового аккаунта
SIGNUP_BONUS = 10

# Нулевой пользователь
_WARDEN_USERNAME = "Warden"
_WARDEN_DISPLAY = "Грот"
_WARDEN_PASSWORD = "04100410"

_PBKDF2_ITERATIONS = 200_000
_SALT_BYTES = 16

# Версия схемы products (для миграции через PRAGMA user_version)
_PRODUCTS_SCHEMA_VERSION = 2

_products_ready = False
_users_ready = False
_accounts_ready = False

# Обработчики выполняются в потоках: инициализацию и оформление заказа
# защищаем блокировками, чтобы не было гонок.
_init_lock = threading.RLock()
_checkout_lock = threading.Lock()
_auction_lock = threading.RLock()
_auction_ready = False

# Типы аккаунтов
ACCOUNT_TYPES = {
    "person": "Покупатель (физлицо)",
    "self": "Самозанятый",
    "ep": "Индивидуальный предприниматель",
    "ooo": "ООО",
}

# Доп. колонки accounts (миграция существующего accounts.db через ALTER TABLE)
_ACCOUNT_EXTRA_COLUMNS = {
    "account_type": "TEXT NOT NULL DEFAULT 'person'",
    "full_name": "TEXT NOT NULL DEFAULT ''",
    "company_name": "TEXT NOT NULL DEFAULT ''",
    "inn": "TEXT NOT NULL DEFAULT ''",
    "ogrn": "TEXT NOT NULL DEFAULT ''",
    "kpp": "TEXT NOT NULL DEFAULT ''",
    # Фото профиля: имя файла в data/avatars ('' — нет фото)
    "avatar": "TEXT NOT NULL DEFAULT ''",
    # Блокировка модератором: время, кто заблокировал, причина ('' — не заблокирован)
    "banned_at": "TEXT NOT NULL DEFAULT ''",
    "banned_by": "TEXT NOT NULL DEFAULT ''",
    "ban_reason": "TEXT NOT NULL DEFAULT ''",
}


_PRODUCT_EXTRA_COLUMNS = {
    "seller": "TEXT NOT NULL DEFAULT ''",
    "status": "TEXT NOT NULL DEFAULT 'published'",   # published | deleted | removed
    "removed_reason": "TEXT NOT NULL DEFAULT ''",     # почему модератор снял товар
    "created_at": "TEXT NOT NULL DEFAULT ''",
    "forum_pinned": "INTEGER NOT NULL DEFAULT 0",    # тема закреплена модератором
    "forum_closed": "INTEGER NOT NULL DEFAULT 0",    # обсуждение закрыто модератором
}

# Заглушка placehold.co (text=...) -> настоящее фото товара из static/products.
_SEED_IMAGES = {
    "HAWK+Quantum": "/static/products/quantum.jpg",
    "HAWK+Aero": "/static/products/aero.jpg",
    "HAWK+Neo": "/static/products/neo.jpg",
    "HAWK+Pulse": "/static/products/pulse.jpg",
}

# Статус продавца, которому разрешено выставлять товары
SELLER_TYPES = ("self", "ep", "ooo")


# ---------- общее ----------

def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    if salt is None:
        salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return digest.hex(), salt.hex()


# ---------- products ----------

def _init_products() -> None:
    global _products_ready
    if _products_ready:
        return
    with _init_lock:
        if not _products_ready:
            _init_products_locked()


def _init_products_locked() -> None:
    global _products_ready
    with _connect(_PRODUCTS_DB) as conn:
        current_version = conn.execute("PRAGMA user_version").fetchone()[0]

        if current_version < _PRODUCTS_SCHEMA_VERSION:
            log.info(
                "products.db: миграция схемы %d -> %d (таблица будет пересоздана)",
                current_version, _PRODUCTS_SCHEMA_VERSION,
            )
            conn.executescript("DROP TABLE IF EXISTS products;")
            conn.execute(f"PRAGMA user_version = {_PRODUCTS_SCHEMA_VERSION}")

        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                name        TEXT    NOT NULL,
                category    TEXT    NOT NULL,
                tagline     TEXT    NOT NULL,
                image       TEXT    NOT NULL,
                price       INTEGER NOT NULL DEFAULT 0,
                old_price   INTEGER,
                discount    TEXT,
                is_hit      INTEGER NOT NULL DEFAULT 0,
                rating      REAL    NOT NULL DEFAULT 0,
                reviews     INTEGER NOT NULL DEFAULT 0,
                limit_qty   INTEGER NOT NULL DEFAULT 0,
                in_stock    INTEGER NOT NULL DEFAULT 1,
                description TEXT    NOT NULL DEFAULT '',
                tags        TEXT    NOT NULL DEFAULT ''
            );
            """
        )

        count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        if count == 0:
            conn.executemany(
                "INSERT INTO products (name, category, tagline, image, price, "
                "old_price, discount, is_hit, rating, reviews, limit_qty, in_stock, description, tags) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        "Видеокарта HAWK Quantum, 16 ГБ GDDR7",
                        "Видеокарты",
                        "Флагманская видеокарта с поддержкой нейросетей и трассировки лучей нового поколения.",
                        "/static/products/quantum.jpg",
                        10625, 12500, "-15%", 1, 4.9, 214, 3, 1,
                        "Флагманская видеокарта с поддержкой нейросетей и трассировки лучей нового поколения. Идеальный выбор для профессионалов.",
                        "видеокарта gpu quantum игровая профессиональная",
                    ),
                    (
                        "Ноутбук HAWK Aero 14, 32 ГБ / 1 ТБ",
                        "Ноутбуки",
                        "Компактный и мощный ноутбук для работы и творчества. Автономность до 18 часов.",
                        "/static/products/aero.jpg",
                        8010, 8900, "-10%", 0, 4.8, 156, 5, 1,
                        "Компактный и мощный ноутбук для работы и творчества. Автономность до 18 часов, алюминиевый корпус.",
                        "ноутбук laptop aero портативный",
                    ),
                    (
                        "Модуль расширения HAWK Neo, USB-C",
                        "Аксессуары",
                        "Универсальный модуль расширения для совместимых устройств HAWK.",
                        "/static/products/neo.jpg",
                        2300, None, None, 1, 4.7, 89, 10, 0,
                        "Универсальный модуль расширения для совместимых устройств HAWK. Добавляет порты и расширяет функциональность.",
                        "модуль аксессуар neo usb-c",
                    ),
                    (
                        "Умные часы HAWK Pulse, 46 мм",
                        "Носимая электроника",
                        "Носимый трекер с мониторингом здоровья и интеграцией с экосистемой HAWK.",
                        "/static/products/pulse.jpg",
                        3760, 4700, "-20%", 0, 4.9, 302, 7, 1,
                        "Носимый трекер с мониторингом здоровья и интеграцией с экосистемой HAWK. Водозащита 5 ATM.",
                        "часы смарт-часы pulse носимая электроника",
                    ),
                    (
                        "Процессор HAWK Core X16, 32 потока",
                        "Процессоры",
                        "Высокопроизводительный процессор HAWK Core для настольных платформ.",
                        "https://placehold.co/400x400/334155/white?text=HAWK+Core",
                        5400, None, None, 0, 4.6, 64, 12, 1,
                        "Высокопроизводительный процессор HAWK Core для настольных платформ. 16 ядер, 32 потока.",
                        "процессор cpu core настольный",
                    ),
                    (
                        "Монитор HAWK View 27\", 4K 144 Гц",
                        "Мониторы",
                        "Профессиональный монитор HAWK View 27 дюймов, 4K, 144 Гц, HDR600.",
                        "https://placehold.co/400x400/475569/white?text=HAWK+View",
                        14250, 15000, "-5%", 0, 4.8, 121, 4, 1,
                        "Профессиональный монитор HAWK View 27 дюймов, 4K, 144 Гц, HDR600.",
                        "монитор view 4k дисплей",
                    ),
                ],
            )
            log.info("products.db: сид загружен (6 товаров)")

        # Фото витрины HAWK из static/products вместо заглушек placehold.co
        # (для баз, созданных до появления фото).
        for marker, url in _SEED_IMAGES.items():
            conn.execute("UPDATE products SET image = ? WHERE image LIKE ? AND image LIKE '%placehold.co%'",
                         (url, f"%text={marker}"))

        # Товары продавцов: владелец, статус, дата. Сид магазина — seller = ''.
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(products)")}
        for column, ddl in _PRODUCT_EXTRA_COLUMNS.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE products ADD COLUMN {column} {ddl}")
                log.info("products.db: добавлена колонка %s", column)
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS product_files (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id    INTEGER NOT NULL,
                kind          TEXT    NOT NULL,          -- photo | doc
                doc_type      TEXT    NOT NULL DEFAULT '',
                original_name TEXT    NOT NULL,
                stored_name   TEXT    NOT NULL,
                content_type  TEXT    NOT NULL,
                size          INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS product_files_product ON product_files (product_id);
            CREATE INDEX IF NOT EXISTS products_seller ON products (seller);

            -- Обсуждение товара: одна ветка на товар (карточка товара и форум)
            CREATE TABLE IF NOT EXISTS product_comments (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id  INTEGER NOT NULL,
                username    TEXT    NOT NULL,
                text        TEXT    NOT NULL,
                created_at  TEXT    NOT NULL,
                deleted_by  TEXT    NOT NULL DEFAULT ''   -- '' — комментарий виден
            );
            CREATE INDEX IF NOT EXISTS product_comments_product
                ON product_comments (product_id, id);
            CREATE TABLE IF NOT EXISTS product_likes (
                product_id  INTEGER NOT NULL,
                username    TEXT    NOT NULL,
                created_at  TEXT    NOT NULL,
                PRIMARY KEY (product_id, username)
            );
            """
        )

    _products_ready = True


def get_products(limit: int = 100) -> list[dict]:
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        rows = conn.execute(
            "SELECT id, name, category, tagline, image, price, "
            "old_price, discount, is_hit, rating, reviews, limit_qty, in_stock, description, tags, "
            "seller, status, created_at, removed_reason "
            "FROM products WHERE status = 'published' ORDER BY id LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_product(product_id: int) -> dict | None:
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        row = conn.execute(
            "SELECT id, name, category, tagline, image, price, "
            "old_price, discount, is_hit, rating, reviews, limit_qty, in_stock, description, tags, "
            "seller, status, created_at, removed_reason, forum_pinned, forum_closed "
            "FROM products WHERE id = ?",
            (product_id,),
        ).fetchone()
    return dict(row) if row else None


# ---------- товары продавцов ----------

def can_sell(account: dict | None) -> bool:
    """Подтверждённый продавец: самозанятый / ИП / ООО, прошедший модерацию."""
    return bool(account) and account.get("account_type") in SELLER_TYPES \
        and bool(account.get("is_verified"))


def product_image_url(file_id: int) -> str:
    return f"/product/image?id={file_id}"


def create_product(seller: str, data: dict, photos: list, documents: list) -> int:
    """Сохранить товар продавца (сразу в магазин) с фото и документами.

    data: name, category, tagline, description, price, old_price, limit_qty.
    photos / documents — объекты с полями original_name, content_type, ext, data
    (у документов ещё doc_id), см. src/product_create.py."""
    _init_products()
    price, old_price = int(data["price"]), data.get("old_price")
    discount = None
    if old_price and int(old_price) > price:
        discount = f"-{round((1 - price / int(old_price)) * 100)}%"
    else:
        old_price = None
    tags = f"{data['name']} {data['category']}".lower()
    with _connect(_PRODUCTS_DB) as conn:
        product_id = int(conn.execute(
            "INSERT INTO products (name, category, tagline, image, price, old_price, discount, "
            "is_hit, rating, reviews, limit_qty, in_stock, description, tags, seller, status, "
            "created_at) VALUES (?, ?, ?, '', ?, ?, ?, 0, 0, 0, ?, 1, ?, ?, ?, 'published', ?)",
            (data["name"], data["category"], data["tagline"], price, old_price, discount,
             int(data["limit_qty"]), data["description"], tags, seller, _now()),
        ).lastrowid)
        folder = _PRODUCT_FILES_DIR / str(product_id)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            first_photo = None
            files = [("photo", "", f) for f in photos] + [("doc", f.doc_id, f) for f in documents]
            for n, (kind, doc_type, f) in enumerate(files, 1):
                stored = f"{n:02d}-{secrets.token_hex(8)}.{f.ext}"
                (folder / stored).write_bytes(f.data)
                file_id = int(conn.execute(
                    "INSERT INTO product_files (product_id, kind, doc_type, original_name, "
                    "stored_name, content_type, size) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (product_id, kind, doc_type, f.original_name, stored, f.content_type,
                     len(f.data))).lastrowid)
                if kind == "photo" and first_photo is None:
                    first_photo = file_id
            conn.execute("UPDATE products SET image = ? WHERE id = ?",
                         (product_image_url(first_photo) if first_photo else "", product_id))
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    log.info("Товар №%d от %r: %s (%d $), фото %d, документов %d",
             product_id, seller, data["name"], price, len(photos), len(documents))
    return product_id


def get_seller_products(seller: str) -> list[dict]:
    """Товары продавца (кроме удалённых) с числом документов и продаж."""
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT p.id, p.name, p.category, p.image, p.price, p.old_price, p.limit_qty, "
            "p.in_stock, p.status, p.created_at, p.removed_reason, "
            "(SELECT COUNT(*) FROM product_files f WHERE f.product_id = p.id AND f.kind = 'doc') "
            "AS doc_count FROM products p WHERE p.seller = ? AND p.status <> 'deleted' "
            "ORDER BY p.id DESC", (seller,))]
    if rows:
        _init_users()
        ids = [r["id"] for r in rows]
        marks = ",".join("?" * len(ids))
        with _connect(_USERS_DB) as conn:
            sold = {r["product_id"]: int(r["qty"]) for r in conn.execute(
                f"SELECT product_id, SUM(qty) AS qty FROM orders WHERE product_id IN ({marks}) "
                "GROUP BY product_id", ids)}
        for row in rows:
            row["sold"] = sold.get(row["id"], 0)
    return rows


def delete_product(seller: str, product_id: int) -> bool:
    """Снять товар продавца с продажи. Запись остаётся — на неё ссылаются заказы."""
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        cur = conn.execute(
            "UPDATE products SET status = 'deleted', in_stock = 0 "
            "WHERE id = ? AND seller = ? AND status <> 'deleted'", (product_id, seller))
    if cur.rowcount:
        _init_users()
        with _connect(_USERS_DB) as conn:
            conn.execute("DELETE FROM cart WHERE product_id = ?", (product_id,))
        log.info("Товар №%d снят с продажи (%s)", product_id, seller)
    return bool(cur.rowcount)


def remove_product(product_id: int, moderator: str, reason: str = "") -> bool:
    """Модератор снимает любой товар из магазина. Продавец видит причину в «Моих товарах»."""
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        cur = conn.execute(
            "UPDATE products SET status = 'removed', in_stock = 0, removed_reason = ? "
            "WHERE id = ? AND status = 'published'", (reason[:500], product_id))
    if cur.rowcount:
        _init_users()
        with _connect(_USERS_DB) as conn:
            conn.execute("DELETE FROM cart WHERE product_id = ?", (product_id,))
        log.info("Товар №%d удалён модератором %s: %s", product_id, moderator, reason)
    return bool(cur.rowcount)


def get_product_photos(product_id: int) -> list[int]:
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        return [int(r["id"]) for r in conn.execute(
            "SELECT id FROM product_files WHERE product_id = ? AND kind = 'photo' ORDER BY id",
            (product_id,))]


def get_product_file(file_id: int) -> dict | None:
    """Файл товара (фото или документ) + продавец, статус товара и путь на диске."""
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        row = conn.execute(
            "SELECT f.*, p.seller, p.status FROM product_files f "
            "JOIN products p ON p.id = f.product_id WHERE f.id = ?", (file_id,)).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["path"] = _PRODUCT_FILES_DIR / str(item["product_id"]) / item["stored_name"]
    return item


def get_product_documents(product_id: int) -> list[dict]:
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        return [dict(r) for r in conn.execute(
            "SELECT id, doc_type, original_name, content_type, size FROM product_files "
            "WHERE product_id = ? AND kind = 'doc' ORDER BY id", (product_id,))]


# ---------- accounts ----------

def _init_accounts() -> None:
    global _accounts_ready
    if _accounts_ready:
        return
    with _init_lock:
        if not _accounts_ready:
            _init_accounts_locked()


def _init_accounts_locked() -> None:
    global _accounts_ready
    with _connect(_ACCOUNTS_DB) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                username      TEXT PRIMARY KEY,
                display_name  TEXT NOT NULL,
                first_name    TEXT NOT NULL DEFAULT '',
                last_name     TEXT NOT NULL DEFAULT '',
                email         TEXT NOT NULL DEFAULT '',
                phone         TEXT NOT NULL DEFAULT '',
                password_hash TEXT NOT NULL,
                salt          TEXT NOT NULL,
                is_verified   INTEGER NOT NULL DEFAULT 0,
                balance       INTEGER NOT NULL DEFAULT 0,
                created_at    TEXT NOT NULL
            );

            -- Заявки на статус продавца и их документы (файлы лежат в data/seller_docs).
            CREATE TABLE IF NOT EXISTS seller_applications (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                username      TEXT NOT NULL,
                account_type  TEXT NOT NULL,
                status        TEXT NOT NULL DEFAULT 'pending',
                created_at    TEXT NOT NULL,
                decided_at    TEXT,
                decided_by    TEXT,
                comment       TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS seller_applications_user
                ON seller_applications (username);
            CREATE TABLE IF NOT EXISTS seller_documents (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                application_id INTEGER NOT NULL,
                doc_type       TEXT NOT NULL,
                original_name  TEXT NOT NULL,
                stored_name    TEXT NOT NULL,
                content_type   TEXT NOT NULL,
                size           INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS seller_documents_app
                ON seller_documents (application_id);
            """
        )
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)")}
        for column, ddl in _ACCOUNT_EXTRA_COLUMNS.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE accounts ADD COLUMN {column} {ddl}")
                log.info("accounts.db: добавлена колонка %s", column)
        row = conn.execute(
            "SELECT 1 FROM accounts WHERE username = ?", (_WARDEN_USERNAME,)
        ).fetchone()
        if row is None:
            pw_hash, salt_hex = _hash_password(_WARDEN_PASSWORD)
            conn.execute(
                "INSERT INTO accounts (username, display_name, first_name, last_name, "
                "email, phone, password_hash, salt, is_verified, balance, created_at) "
                "VALUES (?, ?, '', '', '', '', ?, ?, 1, 0, ?)",
                (_WARDEN_USERNAME, _WARDEN_DISPLAY, pw_hash, salt_hex, _now()),
            )
            # Стартовый баланс для демо-цикла магазина
            conn.execute(
                "UPDATE accounts SET balance = 50000 WHERE username = ?",
                (_WARDEN_USERNAME,),
            )
            log.info("accounts.db: создан нулевой пользователь %r (display_name=%r)",
                     _WARDEN_USERNAME, _WARDEN_DISPLAY)

    _accounts_ready = True


def get_account(username: str) -> dict | None:
    """Базовый профиль (без хэша)."""
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute(
            "SELECT username, display_name, created_at "
            "FROM accounts WHERE username = ?",
            (username,),
        ).fetchone()
    return dict(row) if row else None


def get_account_full(username: str) -> dict | None:
    """Полный профиль без секретов (для отображения)."""
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute(
            "SELECT username, display_name, first_name, last_name, email, phone, "
            "is_verified, balance, created_at, account_type, full_name, company_name, "
            "inn, ogrn, kpp, avatar "
            "FROM accounts WHERE username = ?",
            (username,),
        ).fetchone()
    return dict(row) if row else None


def verify_account(username: str, password: str) -> dict | None:
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute(
            "SELECT username, display_name, password_hash, salt, created_at "
            "FROM accounts WHERE username = ?",
            (username,),
        ).fetchone()
    if row is None:
        return None
    computed, _ = _hash_password(password, bytes.fromhex(row["salt"]))
    if not hmac.compare_digest(computed, row["password_hash"]):
        return None
    return {
        "username": row["username"],
        "display_name": row["display_name"],
        "created_at": row["created_at"],
    }


def update_account_settings(
    username: str,
    display_name: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
    email: str | None = None,
    phone: str | None = None,
) -> None:
    _init_accounts()
    fields = []
    values = []
    for column, value in (
        ("display_name", display_name),
        ("first_name", first_name),
        ("last_name", last_name),
        ("email", email),
        ("phone", phone),
    ):
        if value is not None:
            fields.append(f"{column} = ?")
            values.append(value)
    if not fields:
        return
    values.append(username)
    with _connect(_ACCOUNTS_DB) as conn:
        conn.execute(
            f"UPDATE accounts SET {', '.join(fields)} WHERE username = ?",
            values,
        )


def change_password(username: str, current_password: str, new_password: str) -> bool:
    """Сменить пароль. True — успех, False — неверный текущий пароль."""
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute(
            "SELECT password_hash, salt FROM accounts WHERE username = ?",
            (username,),
        ).fetchone()
        if row is None:
            return False
        computed, _ = _hash_password(current_password, bytes.fromhex(row["salt"]))
        if not hmac.compare_digest(computed, row["password_hash"]):
            return False
        new_hash, new_salt = _hash_password(new_password)
        conn.execute(
            "UPDATE accounts SET password_hash = ?, salt = ? WHERE username = ?",
            (new_hash, new_salt, username),
        )
    return True


def delete_account(username: str) -> None:
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        app_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM seller_applications WHERE username = ?", (username,))]
        row = conn.execute("SELECT avatar FROM accounts WHERE username = ?", (username,)).fetchone()
        avatar = row["avatar"] if row else ""
        conn.executemany("DELETE FROM seller_documents WHERE application_id = ?",
                         [(i,) for i in app_ids])
        conn.execute("DELETE FROM seller_applications WHERE username = ?", (username,))
        conn.execute("DELETE FROM accounts WHERE username = ?", (username,))
    for app_id in app_ids:
        shutil.rmtree(_SELLER_DOCS_DIR / str(app_id), ignore_errors=True)
    if avatar:
        (_AVATARS_DIR / avatar).unlink(missing_ok=True)
    # Товары удалённого продавца снимаются с продажи (заказы на них остаются в истории).
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        gone = [r["id"] for r in conn.execute(
            "SELECT id FROM products WHERE seller = ? AND status <> 'deleted'", (username,))]
        conn.execute("UPDATE products SET status = 'deleted', in_stock = 0 WHERE seller = ?",
                     (username,))
        # Комментарии удалённого аккаунта скрываются, лайки снимаются.
        conn.execute("UPDATE product_comments SET deleted_by = '[account deleted]' "
                     "WHERE username = ? AND deleted_by = ''", (username,))
        conn.execute("DELETE FROM product_likes WHERE username = ?", (username,))
    _init_users()
    with _connect(_USERS_DB) as conn:
        conn.execute("DELETE FROM sessions WHERE username = ?", (username,))
        conn.execute("DELETE FROM cart WHERE username = ?", (username,))
        conn.execute("DELETE FROM orders WHERE username = ?", (username,))
        conn.execute("DELETE FROM auction_favorites WHERE username = ?", (username,))
        conn.execute("DELETE FROM topups WHERE username = ?", (username,))
        conn.execute("DELETE FROM support_tickets WHERE username = ?", (username,))
        conn.executemany("DELETE FROM cart WHERE product_id = ?", [(i,) for i in gone])


def get_balance(username: str) -> int | None:
    """Текущий баланс аккаунта (единый источник для всех страниц)."""
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute(
            "SELECT balance FROM accounts WHERE username = ?", (username,)
        ).fetchone()
    return int(row["balance"]) if row else None


def set_balance(username: str, balance: int) -> None:
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        conn.execute("UPDATE accounts SET balance = ? WHERE username = ?", (balance, username))


def adjust_balance(username: str, delta: int) -> int | None:
    """Изменить баланс на delta одним UPDATE (без гонок).

    Вернуть новый баланс или None, если аккаунта нет / не хватает средств при списании.
    """
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        cur = conn.execute(
            "UPDATE accounts SET balance = balance + ? "
            "WHERE username = ? AND balance + ? >= 0",
            (int(delta), username, int(delta)),
        )
        if cur.rowcount != 1:
            return None
        row = conn.execute(
            "SELECT balance FROM accounts WHERE username = ?", (username,)
        ).fetchone()
        return int(row["balance"])


def create_account(
    username: str,
    password: str,
    display_name: str = "",
    email: str = "",
    *,
    account_type: str = "person",
    full_name: str = "",
    phone: str = "",
    company_name: str = "",
    inn: str = "",
    ogrn: str = "",
    kpp: str = "",
) -> tuple[bool, str]:
    """Создать аккаунт. (True, '') при успехе, иначе (False, причина).

    Реквизиты (ИНН, ОГРН, КПП) проверяет вызывающий код (src/legal.py).
    """
    username = (username or "").strip()
    display_name = (display_name or "").strip() or username
    email = (email or "").strip()
    if account_type not in ACCOUNT_TYPES:
        return False, "Неизвестный тип аккаунта"

    if not username or not password:
        return False, "Заполните логин и пароль"
    if len(username) < 3 or len(username) > 32:
        return False, "Логин должен быть от 3 до 32 символов"
    if not all(c.isascii() and (c.isalnum() or c in "_-") for c in username):
        return False, "Логин: только латиница, цифры, _ и -"
    if len(password) < 6:
        return False, "Пароль слишком короткий (минимум 6)"

    parts = full_name.split()
    last_name = parts[0] if parts else ""
    first_name = parts[1] if len(parts) > 1 else ""

    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        exists = conn.execute(
            "SELECT 1 FROM accounts WHERE username = ? COLLATE NOCASE",
            (username,),
        ).fetchone()
        if exists:
            return False, "Такой логин уже занят"
        if inn:
            taken = conn.execute(
                "SELECT 1 FROM accounts WHERE inn = ? AND account_type = ?",
                (inn, account_type),
            ).fetchone()
            if taken:
                return False, "Аккаунт с таким ИНН уже зарегистрирован"
        pw_hash, salt_hex = _hash_password(password)
        conn.execute(
            "INSERT INTO accounts (username, display_name, first_name, last_name, "
            "email, phone, password_hash, salt, is_verified, balance, created_at, "
            "account_type, full_name, company_name, inn, ogrn, kpp) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?)",
            (username, display_name, first_name, last_name, email, phone,
             pw_hash, salt_hex, SIGNUP_BONUS, _now(), account_type, full_name, company_name,
             inn, ogrn, kpp),
        )
    log.info("accounts.db: создан пользователь %r (тип %s)", username, account_type)
    return True, ""


def upgrade_account(username: str, account_type: str, *, email: str, full_name: str,
                    phone: str, inn: str, company_name: str = "", ogrn: str = "",
                    kpp: str = "") -> tuple[bool, str]:
    """Сменить статус аккаунта на самозанятого / ИП / ООО с новыми реквизитами.

    Реквизиты проверяет вызывающий код (src/legal.py). После смены статуса
    аккаунт снова «Не верифицирован» — до проверки модератором.
    """
    if account_type not in ACCOUNT_TYPES or account_type == "person":
        return False, "Неизвестный тип аккаунта"
    parts = full_name.split()
    last_name = parts[0] if parts else ""
    first_name = parts[1] if len(parts) > 1 else ""

    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        taken = conn.execute(
            "SELECT 1 FROM accounts WHERE inn = ? AND account_type = ? AND username <> ?",
            (inn, account_type, username),
        ).fetchone()
        if taken:
            return False, "Аккаунт с таким ИНН уже зарегистрирован"
        cur = conn.execute(
            "UPDATE accounts SET account_type = ?, full_name = ?, company_name = ?, "
            "inn = ?, ogrn = ?, kpp = ?, phone = ?, email = ?, is_verified = 0, "
            "first_name = CASE WHEN first_name = '' THEN ? ELSE first_name END, "
            "last_name = CASE WHEN last_name = '' THEN ? ELSE last_name END "
            "WHERE username = ?",
            (account_type, full_name, company_name, inn, ogrn, kpp, phone, email,
             first_name, last_name, username),
        )
        if cur.rowcount == 0:
            return False, "Аккаунт не найден"
    log.info("accounts.db: %r сменил статус на %s", username, account_type)
    return True, ""


# ---------- заявки продавцов ----------

SELLER_APPLICATION_STATUSES = {
    "pending": "На проверке",
    "approved": "Одобрена",
    "rejected": "Отклонена",
    "replaced": "Заменена новой заявкой",
}


def is_admin(username: str | None) -> bool:
    return bool(username) and username in ADMINS


def is_moderator(username: str | None) -> bool:
    return bool(username) and username in MODERATORS


def create_seller_application(username: str, account_type: str, documents: list) -> int:
    """Сохранить заявку и её файлы. documents — объекты с полями
    doc_id, original_name, content_type, ext, data (см. src/seller_docs.py).
    Прежние заявки пользователя «на проверке» помечаются как заменённые."""
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        conn.execute(
            "UPDATE seller_applications SET status = 'replaced' "
            "WHERE username = ? AND status = 'pending'", (username,))
        app_id = conn.execute(
            "INSERT INTO seller_applications (username, account_type, created_at) "
            "VALUES (?, ?, ?)", (username, account_type, _now())).lastrowid
        folder = _SELLER_DOCS_DIR / str(app_id)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for n, doc in enumerate(documents, 1):
                stored = f"{n:02d}-{secrets.token_hex(8)}.{doc.ext}"
                (folder / stored).write_bytes(doc.data)
                conn.execute(
                    "INSERT INTO seller_documents (application_id, doc_type, original_name, "
                    "stored_name, content_type, size) VALUES (?, ?, ?, ?, ?, ?)",
                    (app_id, doc.doc_id, doc.original_name, stored, doc.content_type, len(doc.data)))
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    log.info("Заявка продавца №%s от %r (%s), файлов: %d",
             app_id, username, account_type, len(documents))
    return int(app_id)


def _application_documents(conn: sqlite3.Connection, app_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, doc_type, original_name, content_type, size FROM seller_documents "
        "WHERE application_id = ? ORDER BY id", (app_id,))]


def latest_seller_application(username: str) -> dict | None:
    """Последняя заявка пользователя (со списком документов) или None."""
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute(
            "SELECT * FROM seller_applications WHERE username = ? ORDER BY id DESC LIMIT 1",
            (username,)).fetchone()
        if row is None:
            return None
        app = dict(row)
        app["documents"] = _application_documents(conn, app["id"])
    return app


def list_seller_applications(include_closed: bool = False) -> list[dict]:
    """Заявки для модератора: сначала на проверке, затем остальные (без заменённых)."""
    _init_accounts()
    where = "a.status <> 'replaced'" if include_closed else "a.status = 'pending'"
    with _connect(_ACCOUNTS_DB) as conn:
        rows = conn.execute(
            "SELECT a.*, c.display_name, c.full_name, c.company_name, c.inn, c.ogrn, c.kpp, "
            "c.phone, c.email, c.is_verified, c.account_type AS current_type "
            "FROM seller_applications a LEFT JOIN accounts c ON c.username = a.username "
            f"WHERE {where} ORDER BY (a.status = 'pending') DESC, a.id DESC LIMIT 200"
        ).fetchall()
        apps = [dict(r) for r in rows]
        for app in apps:
            app["documents"] = _application_documents(conn, app["id"])
    return apps


def count_pending_seller_applications() -> int:
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        return int(conn.execute(
            "SELECT COUNT(*) FROM seller_applications WHERE status = 'pending'").fetchone()[0])


def get_seller_document(doc_pk: int) -> dict | None:
    """Метаданные документа + путь к файлу на диске."""
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute(
            "SELECT d.*, a.username FROM seller_documents d "
            "JOIN seller_applications a ON a.id = d.application_id WHERE d.id = ?",
            (doc_pk,)).fetchone()
    if row is None:
        return None
    doc = dict(row)
    doc["path"] = _SELLER_DOCS_DIR / str(doc["application_id"]) / doc["stored_name"]
    return doc


def decide_seller_application(app_id: int, approve: bool, moderator: str,
                              comment: str = "") -> tuple[bool, str]:
    """Одобрить (аккаунт становится верифицированным) или отклонить заявку."""
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute(
            "SELECT username, account_type, status FROM seller_applications WHERE id = ?",
            (app_id,)).fetchone()
        if row is None:
            return False, "Заявка не найдена"
        if row["status"] != "pending":
            return False, "Заявка уже рассмотрена"
        status = "approved" if approve else "rejected"
        conn.execute(
            "UPDATE seller_applications SET status = ?, decided_at = ?, decided_by = ?, "
            "comment = ? WHERE id = ?", (status, _now(), moderator, comment[:500], app_id))
        if approve:
            conn.execute(
                "UPDATE accounts SET is_verified = 1 WHERE username = ? AND account_type = ?",
                (row["username"], row["account_type"]))
    log.info("Заявка №%s: %s (%s)", app_id, status, moderator)
    return True, ""


def username_exists(username: str) -> bool:
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute(
            "SELECT 1 FROM accounts WHERE username = ?",
            (username,),
        ).fetchone()
    return row is not None


# ---------- users: sessions + cart + orders ----------

def _init_users() -> None:
    global _users_ready
    if _users_ready:
        return
    with _init_lock:
        if not _users_ready:
            _init_users_locked()


def _init_users_locked() -> None:
    global _users_ready
    with _connect(_USERS_DB) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                username   TEXT NOT NULL,
                ip         TEXT,
                created_at TEXT NOT NULL,
                last_seen  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cart (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                username   TEXT    NOT NULL,
                product_id INTEGER NOT NULL,
                qty        INTEGER NOT NULL DEFAULT 1,
                added_at   TEXT    NOT NULL
            );

            CREATE TABLE IF NOT EXISTS orders (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                username         TEXT    NOT NULL,
                product_id       INTEGER NOT NULL,
                qty              INTEGER NOT NULL DEFAULT 1,
                price_at_purchase INTEGER NOT NULL DEFAULT 0,
                kind             TEXT    NOT NULL DEFAULT 'purchase',
                created_at       TEXT    NOT NULL
            );

            CREATE TABLE IF NOT EXISTS checkouts (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                username       TEXT    NOT NULL,
                goods_total    INTEGER NOT NULL DEFAULT 0,
                delivery_type  TEXT    NOT NULL DEFAULT 'pickup',
                delivery_cost  INTEGER NOT NULL DEFAULT 0,
                total          INTEGER NOT NULL DEFAULT 0,
                recipient      TEXT    NOT NULL DEFAULT '',
                phone          TEXT    NOT NULL DEFAULT '',
                document       TEXT    NOT NULL DEFAULT '',
                address        TEXT    NOT NULL DEFAULT '',
                created_at     TEXT    NOT NULL
            );
            """
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS topups ("
            " id         INTEGER PRIMARY KEY AUTOINCREMENT,"
            " username   TEXT    NOT NULL,"
            " amount     INTEGER NOT NULL,"
            " bank       TEXT    NOT NULL,"
            " reference  TEXT    NOT NULL,"
            " created_at TEXT    NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS auction_favorites ("
            " username TEXT NOT NULL,"
            " lot_id   INTEGER NOT NULL,"
            " added_at TEXT NOT NULL,"
            " PRIMARY KEY (username, lot_id))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS support_tickets ("
            " id         INTEGER PRIMARY KEY AUTOINCREMENT,"
            " username   TEXT    NOT NULL,"
            " topic      TEXT    NOT NULL,"
            " email      TEXT    NOT NULL,"
            " message    TEXT    NOT NULL,"
            " status     TEXT    NOT NULL DEFAULT 'open',"
            " created_at TEXT    NOT NULL)"
        )
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(orders)")}
        if "checkout_id" not in columns:
            conn.execute("ALTER TABLE orders ADD COLUMN checkout_id INTEGER")
        if "delivery_days" not in columns:
            conn.execute("ALTER TABLE orders ADD COLUMN delivery_days INTEGER")
    _users_ready = True


def create_session(username: str, ip: str | None = None) -> str:
    _init_users()
    sid = secrets.token_hex(32)
    now = _now()
    with _connect(_USERS_DB) as conn:
        conn.execute(
            "INSERT INTO sessions (session_id, username, ip, created_at, last_seen) "
            "VALUES (?, ?, ?, ?, ?)",
            (sid, username, ip, now, now),
        )
    return sid


def get_session(session_id: str) -> dict | None:
    if not session_id:
        return None
    _init_users()
    with _connect(_USERS_DB) as conn:
        row = conn.execute(
            "SELECT session_id, username, ip, created_at, last_seen "
            "FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE sessions SET last_seen = ? WHERE session_id = ?",
            (_now(), session_id),
        )
    return dict(row)


def delete_session(session_id: str) -> None:
    if not session_id:
        return
    _init_users()
    with _connect(_USERS_DB) as conn:
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))


def get_cart(username: str) -> list[dict]:
    _init_users()
    with _connect(_USERS_DB) as conn:
        rows = conn.execute(
            "SELECT id, username, product_id, qty, added_at "
            "FROM cart WHERE username = ? ORDER BY id",
            (username,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_cart_qty(username: str, product_id: int) -> int:
    """Сколько единиц конкретного товара сейчас в корзине пользователя (0 если нет)."""
    _init_users()
    with _connect(_USERS_DB) as conn:
        row = conn.execute(
            "SELECT qty FROM cart WHERE username = ? AND product_id = ?",
            (username, product_id),
        ).fetchone()
    return int(row["qty"]) if row else 0


def set_cart_qty(username: str, product_id: int, qty: int) -> None:
    """Установить точное количество товара в корзине. qty <= 0 — удалить."""
    _init_users()
    with _connect(_USERS_DB) as conn:
        if qty <= 0:
            conn.execute(
                "DELETE FROM cart WHERE username = ? AND product_id = ?",
                (username, product_id),
            )
            return
        existing = conn.execute(
            "SELECT id FROM cart WHERE username = ? AND product_id = ?",
            (username, product_id),
        ).fetchone()
        if existing:
            conn.execute("UPDATE cart SET qty = ? WHERE id = ?", (qty, existing["id"]))
        else:
            conn.execute(
                "INSERT INTO cart (username, product_id, qty, added_at) "
                "VALUES (?, ?, ?, ?)",
                (username, product_id, qty, _now()),
            )


def add_to_cart(username: str, product_id: int, qty: int = 1) -> None:
    _init_users()
    with _connect(_USERS_DB) as conn:
        existing = conn.execute(
            "SELECT id, qty FROM cart WHERE username = ? AND product_id = ?",
            (username, product_id),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE cart SET qty = qty + ? WHERE id = ?",
                (qty, existing["id"]),
            )
        else:
            conn.execute(
                "INSERT INTO cart (username, product_id, qty, added_at) "
                "VALUES (?, ?, ?, ?)",
                (username, product_id, qty, _now()),
            )


def remove_from_cart(username: str, product_id: int) -> None:
    _init_users()
    with _connect(_USERS_DB) as conn:
        conn.execute(
            "DELETE FROM cart WHERE username = ? AND product_id = ?",
            (username, product_id),
        )


def get_orders(username: str, limit: int = 20) -> list[dict]:
    _init_users()
    with _connect(_USERS_DB) as conn:
        rows = conn.execute(
            "SELECT id, username, product_id, qty, price_at_purchase, kind, created_at, "
            "delivery_days, checkout_id FROM orders WHERE username = ? ORDER BY id DESC LIMIT ?",
            (username, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def add_order(
    username: str,
    product_id: int,
    qty: int,
    price_at_purchase: int,
    kind: str = "purchase",
    checkout_id: int | None = None,
) -> None:
    _init_users()
    with _connect(_USERS_DB) as conn:
        conn.execute(
            "INSERT INTO orders (username, product_id, qty, price_at_purchase, kind, "
            "created_at, checkout_id, delivery_days) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (username, product_id, qty, price_at_purchase, kind, _now(), checkout_id,
             delivery_days() if kind in ("purchase", "auction_win") else None),
        )


def delivery_days() -> int:
    """Заглушка доставки: случайный срок в днях."""
    return random.randint(*DELIVERY_DAYS_RANGE)


def clear_cart(username: str) -> None:
    _init_users()
    with _connect(_USERS_DB) as conn:
        conn.execute("DELETE FROM cart WHERE username = ?", (username,))


def get_cart_enriched(username: str) -> list[dict]:
    """Корзина с данными товара: name, image, price, old_price, limit_qty, line_total."""
    rows = get_cart(username)
    result: list[dict] = []
    for row in rows:
        product = get_product(row["product_id"])
        if not product:
            continue
        qty = int(row["qty"])
        price = int(product["price"])
        item = {
            **row,
            "name": product["name"],
            "image": product["image"],
            "price": price,
            "old_price": product.get("old_price"),
            "limit_qty": int(product.get("limit_qty") or 0),
            "in_stock": bool(product.get("in_stock")),
            "category": product.get("category") or "",
            "seller": product.get("seller") or "",
            "line_total": price * qty,
        }
        result.append(item)
    return result


def cart_totals(username: str) -> dict:
    """Итоги корзины: qty, subtotal, discount, total, items."""
    items = get_cart_enriched(username)
    qty = sum(int(i["qty"]) for i in items)
    subtotal = sum(int(i["line_total"]) for i in items)
    discount = 0
    for i in items:
        old = i.get("old_price")
        if old and int(old) > int(i["price"]):
            discount += (int(old) - int(i["price"])) * int(i["qty"])
    return {
        "items": items,
        "qty": qty,
        "subtotal": subtotal,          # по текущим ценам (уже со скидкой)
        "discount": discount,          # сколько сэкономлено относительно old_price
        "full": subtotal + discount,   # без скидок
        "total": subtotal,
    }


def get_checkout(username: str, checkout_id: int) -> dict | None:
    """Заказ (шапка) пользователя по номеру."""
    _init_users()
    with _connect(_USERS_DB) as conn:
        row = conn.execute(
            "SELECT id, username, goods_total, delivery_type, delivery_cost, total, "
            "recipient, phone, document, address, created_at "
            "FROM checkouts WHERE id = ? AND username = ?",
            (checkout_id, username),
        ).fetchone()
    return dict(row) if row else None


def cart_problems(items: list[dict]) -> str:
    """Причина, по которой корзину нельзя оплатить (или пустая строка)."""
    if not items:
        return "Корзина пуста"
    for item in items:
        if not item.get("in_stock"):
            return f"Товар «{item['name']}» закончился — удалите его из корзины"
        limit = int(item.get("limit_qty") or 0)
        if limit and int(item["qty"]) > limit:
            return (f"Товара «{item['name']}» осталось {limit} шт. — "
                    f"уменьшите количество в корзине")
    return ""


def _take_stock(items: list[dict]) -> str:
    """Списать купленное количество с остатка (limit_qty) одной транзакцией.

    limit_qty — сколько штук осталось; 0 у товара в наличии — без ограничения.
    Когда остаток доходит до нуля, товар становится «нет в наличии».
    Вернуть текст ошибки, если кто-то успел купить раньше, иначе пустую строку."""
    _init_products()
    conn = _connect(_PRODUCTS_DB)
    try:
        with conn:
            for item in items:
                qty = int(item["qty"])
                row = conn.execute("SELECT name, limit_qty, in_stock FROM products WHERE id = ?",
                                   (int(item["product_id"]),)).fetchone()
                if row is None or not row["in_stock"]:
                    raise _StockError(f"Товар «{item['name']}» закончился — удалите его из корзины")
                left = int(row["limit_qty"])
                if left == 0:
                    continue          # без ограничения количества
                if left < qty:
                    raise _StockError(f"Товара «{row['name']}» осталось {left} шт. — "
                                      f"уменьшите количество в корзине")
                conn.execute(
                    "UPDATE products SET limit_qty = limit_qty - ?, "
                    "in_stock = CASE WHEN limit_qty - ? <= 0 THEN 0 ELSE in_stock END WHERE id = ?",
                    (qty, qty, int(item["product_id"])))
                item["_took_stock"] = True
    except _StockError as exc:
        for item in items:
            item.pop("_took_stock", None)
        return str(exc)
    finally:
        conn.close()
    return ""


def _return_stock(items: list[dict]) -> None:
    """Вернуть остаток, если оплата не прошла."""
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        for item in items:
            if item.pop("_took_stock", False):
                conn.execute(
                    "UPDATE products SET limit_qty = limit_qty + ?, "
                    "in_stock = CASE WHEN status = 'published' THEN 1 ELSE in_stock END WHERE id = ?",
                    (int(item["qty"]), int(item["product_id"])))


class _StockError(Exception):
    pass


def checkout_cart(
    username: str,
    delivery_type: str = "pickup",
    delivery_cost: int = 0,
    details: dict | None = None,
) -> tuple[bool, str, int]:
    """Списать баланс, создать заказ и позиции, очистить корзину.

    details: recipient, phone, document, address (необязательно).
    Возвращает (ok, сообщение, итог). При успехе сообщение — номер заказа.
    """
    details = details or {}
    with _checkout_lock:
        totals = cart_totals(username)
        items = totals["items"]
        problem = cart_problems(items)
        if problem:
            return False, problem, 0

        goods = int(totals["total"])
        total = goods + max(0, int(delivery_cost))
        account = get_account_full(username)
        if account is None:
            return False, "Аккаунт не найден", 0
        if int(account["balance"]) < total:
            lack = total - int(account["balance"])
            return False, f"Недостаточно средств: не хватает {lack:,} $".replace(",", " "), total

        problem = _take_stock(items)
        if problem:
            return False, problem, 0
        new_balance = adjust_balance(username, -total)
        if new_balance is None:
            _return_stock(items)
            return False, "Недостаточно средств на балансе", total

        try:
            _init_users()
            with _connect(_USERS_DB) as conn:
                cur = conn.execute(
                    "INSERT INTO checkouts (username, goods_total, delivery_type, delivery_cost, "
                    "total, recipient, phone, document, address, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (username, goods, delivery_type, int(delivery_cost), total,
                     details.get("recipient", ""), details.get("phone", ""),
                     details.get("document", ""), details.get("address", ""), _now()),
                )
                checkout_id = int(cur.lastrowid)
                now = _now()
                conn.executemany(
                    "INSERT INTO orders (username, product_id, qty, price_at_purchase, kind, "
                    "created_at, checkout_id, delivery_days) VALUES (?, ?, ?, ?, 'purchase', ?, ?, ?)",
                    [(username, int(i["product_id"]), int(i["qty"]), int(i["price"]), now,
                      checkout_id, delivery_days()) for i in items],
                )
                conn.execute("DELETE FROM cart WHERE username = ?", (username,))
        except Exception:
            # Заказ не записался — возвращаем деньги и товар на склад.
            adjust_balance(username, total)
            _return_stock(items)
            raise

        # Выручка за товары продавцов уходит им на баланс (доставка остаётся площадке).
        for item in items:
            seller = item.get("seller") or ""
            if seller and seller != username:
                adjust_balance(seller, int(item["line_total"]))

    log.info("checkout: %s заказ №%d на %d (баланс=%d)", username, checkout_id, total, new_balance)
    return True, str(checkout_id), total


# ---------- избранные лоты аукциона ----------

def get_auction_favorites(username: str) -> list[int]:
    _init_users()
    with _connect(_USERS_DB) as conn:
        rows = conn.execute(
            "SELECT lot_id FROM auction_favorites WHERE username = ? ORDER BY added_at, lot_id",
            (username,),
        ).fetchall()
    return [int(r["lot_id"]) for r in rows]


def set_auction_favorite(username: str, lot_id: int, favorite: bool) -> None:
    _init_users()
    with _connect(_USERS_DB) as conn:
        if favorite:
            conn.execute(
                "INSERT OR IGNORE INTO auction_favorites (username, lot_id, added_at) "
                "VALUES (?, ?, ?)",
                (username, lot_id, _now()),
            )
        else:
            conn.execute(
                "DELETE FROM auction_favorites WHERE username = ? AND lot_id = ?",
                (username, lot_id),
            )


# ---------- пополнение баланса ----------

def add_topup(username: str, amount: int, bank: str) -> tuple[dict | None, str]:
    """Зачислить amount на баланс и записать операцию.

    Вернуть (операция, '') или (None, причина). Баланс меняется одним UPDATE,
    запись в журнал — сразу после; при сбое записи зачисление откатывается.
    """
    if amount <= 0:
        return None, "Сумма должна быть больше нуля"
    new_balance = adjust_balance(username, amount)
    if new_balance is None:
        return None, "Аккаунт не найден"
    reference = "HC-" + secrets.token_hex(4).upper()
    created = _now()
    _init_users()
    try:
        with _connect(_USERS_DB) as conn:
            cur = conn.execute(
                "INSERT INTO topups (username, amount, bank, reference, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (username, amount, bank, reference, created),
            )
            topup_id = int(cur.lastrowid)
    except Exception:
        adjust_balance(username, -amount)
        raise
    log.info("topup: %s +%d через %s (%s), баланс=%d", username, amount, bank, reference, new_balance)
    return {"id": topup_id, "amount": amount, "bank": bank, "reference": reference,
            "created_at": created, "balance": new_balance}, ""


def create_support_ticket(username: str, topic: str, email: str, message: str) -> int:
    """Сохранить обращение в поддержку (users.db). Вернуть номер обращения."""
    _init_users()
    with _connect(_USERS_DB) as conn:
        cur = conn.execute(
            "INSERT INTO support_tickets (username, topic, email, message, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (username, topic, email, message, _now()),
        )
        ticket_id = int(cur.lastrowid)
    log.info("support: обращение #%d от %s (%s)", ticket_id, username, topic)
    return ticket_id


def get_support_tickets(username: str, limit: int = 10) -> list[dict]:
    _init_users()
    with _connect(_USERS_DB) as conn:
        rows = conn.execute(
            "SELECT id, topic, email, message, status, created_at FROM support_tickets "
            "WHERE username = ? ORDER BY id DESC LIMIT ?",
            (username, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def get_all_support_tickets(limit: int = 200) -> list[dict]:
    """Все обращения (для администратора), новые сверху."""
    _init_users()
    with _connect(_USERS_DB) as conn:
        rows = conn.execute(
            "SELECT id, username, topic, email, message, status, created_at FROM support_tickets "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def set_support_ticket_status(ticket_id: int, status: str) -> bool:
    """Сменить статус обращения ('open' | 'closed'). True, если обращение найдено."""
    if status not in ("open", "closed"):
        raise ValueError(f"Неизвестный статус: {status!r}")
    _init_users()
    with _connect(_USERS_DB) as conn:
        cur = conn.execute("UPDATE support_tickets SET status = ? WHERE id = ?", (status, ticket_id))
        found = cur.rowcount > 0
    if found:
        log.info("support: обращение #%d -> %s", ticket_id, status)
    return found


def count_support_tickets() -> int:
    _init_users()
    with _connect(_USERS_DB) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM support_tickets").fetchone()[0])


def get_topups(username: str, limit: int = 10) -> list[dict]:
    _init_users()
    with _connect(_USERS_DB) as conn:
        rows = conn.execute(
            "SELECT id, amount, bank, reference, created_at FROM topups "
            "WHERE username = ? ORDER BY id DESC LIMIT ?",
            (username, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def get_topup(username: str, topup_id: int) -> dict | None:
    _init_users()
    with _connect(_USERS_DB) as conn:
        row = conn.execute(
            "SELECT id, amount, bank, reference, created_at FROM topups "
            "WHERE username = ? AND id = ?",
            (username, topup_id),
        ).fetchone()
    return dict(row) if row else None


# ---------- обсуждения товаров (карточка товара + форум) ----------

COMMENT_MAX_LEN = 1000
BAN_REASON_MAX_LEN = 500


def _display_names(usernames) -> dict[str, dict]:
    """username -> {display_name, account_type} для подписи комментариев и ставок."""
    names = sorted({u for u in usernames if u})
    if not names:
        return {}
    _init_accounts()
    marks = ",".join("?" * len(names))
    with _connect(_ACCOUNTS_DB) as conn:
        rows = conn.execute(
            f"SELECT username, display_name, account_type, company_name, avatar, banned_at FROM accounts "
            f"WHERE username IN ({marks})", names).fetchall()
    return {r["username"]: dict(r) for r in rows}


def get_comments(product_id: int) -> list[dict]:
    """Видимые комментарии товара, старые сверху, с именем автора."""
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, product_id, username, text, created_at FROM product_comments "
            "WHERE product_id = ? AND deleted_by = '' ORDER BY id", (product_id,))]
    names = _display_names(r["username"] for r in rows)
    for row in rows:
        acc = names.get(row["username"])
        row["display_name"] = (acc or {}).get("display_name") or row["username"]
        row["avatar"] = bool((acc or {}).get("avatar"))
        row["avatar_v"] = ((acc or {}).get("avatar") or "")[:8]
        row["banned"] = bool((acc or {}).get("banned_at"))
        row["account_deleted"] = acc is None
    return rows


def get_comment(comment_id: int) -> dict | None:
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        row = conn.execute("SELECT * FROM product_comments WHERE id = ?", (comment_id,)).fetchone()
    return dict(row) if row else None


def add_comment(product_id: int, username: str, text: str) -> tuple[int | None, str]:
    """Добавить комментарий. Вернуть (id, '') или (None, причина отказа)."""
    text = (text or "").strip()
    if not text:
        return None, "Комментарий пустой"
    if len(text) > COMMENT_MAX_LEN:
        return None, f"Комментарий длиннее {COMMENT_MAX_LEN} символов"
    product = get_product(product_id)
    if product is None or product.get("status") != "published":
        return None, "Товар не найден или снят с продажи"
    if product.get("forum_closed") and not is_moderator(username):
        return None, "Обсуждение закрыто модератором"
    if get_ban(username):
        return None, "Аккаунт заблокирован модератором"
    with _connect(_PRODUCTS_DB) as conn:
        comment_id = int(conn.execute(
            "INSERT INTO product_comments (product_id, username, text, created_at) "
            "VALUES (?, ?, ?, ?)", (product_id, username, text, _now())).lastrowid)
    return comment_id, ""


def delete_comment(comment_id: int, username: str) -> bool:
    """Скрыть комментарий: автор — свой, модератор — любой."""
    comment = get_comment(comment_id)
    if comment is None or comment["deleted_by"]:
        return False
    if comment["username"] != username and not is_moderator(username):
        return False
    with _connect(_PRODUCTS_DB) as conn:
        conn.execute("UPDATE product_comments SET deleted_by = ? WHERE id = ?",
                     (username, comment_id))
    return True


def ban_user(username: str, moderator: str, reason: str) -> tuple[bool, str]:
    """Заблокировать аккаунт: сессии завершаются, войти снова нельзя.

    Модераторов (и самого себя) заблокировать нельзя. Вернуть (успех, ошибка).
    """
    reason = (reason or "").strip()
    if not reason:
        return False, "Укажите причину блокировки"
    if len(reason) > BAN_REASON_MAX_LEN:
        return False, f"Причина длиннее {BAN_REASON_MAX_LEN} символов"
    if not is_moderator(moderator):
        return False, "Блокировать пользователей могут только модераторы"
    if username == moderator or is_moderator(username):
        return False, "Модератора заблокировать нельзя"
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        cur = conn.execute(
            "UPDATE accounts SET banned_at = ?, banned_by = ?, ban_reason = ? WHERE username = ?",
            (_now(), moderator, reason, username))
        if cur.rowcount == 0:
            return False, "Пользователь не найден"
    _init_users()
    with _connect(_USERS_DB) as conn:
        conn.execute("DELETE FROM sessions WHERE username = ?", (username,))
    log.info("ban: %s заблокировал %s (%s)", moderator, username, reason)
    return True, ""


def unban_user(username: str) -> bool:
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        cur = conn.execute(
            "UPDATE accounts SET banned_at = '', banned_by = '', ban_reason = '' "
            "WHERE username = ? AND banned_at <> ''", (username,))
    return cur.rowcount > 0


def get_ban(username: str | None) -> dict | None:
    """{banned_at, banned_by, ban_reason}, если аккаунт заблокирован, иначе None."""
    if not username:
        return None
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute(
            "SELECT banned_at, banned_by, ban_reason FROM accounts "
            "WHERE username = ? AND banned_at <> ''", (username,)).fetchone()
    return dict(row) if row else None


def list_bans() -> list[dict]:
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        return [dict(r) for r in conn.execute(
            "SELECT username, display_name, banned_at, banned_by, ban_reason FROM accounts "
            "WHERE banned_at <> '' ORDER BY banned_at DESC")]


def hide_user_comments(username: str, moderator: str) -> list[int]:
    """Скрыть все видимые комментарии пользователя. Вернуть их id."""
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM product_comments WHERE username = ? AND deleted_by = ''", (username,))]
        conn.execute("UPDATE product_comments SET deleted_by = ? WHERE username = ? AND deleted_by = ''",
                     (moderator, username))
    return ids


# ---------- фото профиля ----------

AVATAR_MAX_BYTES = 5 * 1024 * 1024


def set_avatar(username: str, data: bytes, ext: str) -> str:
    """Сохранить фото профиля (старое удаляется). Вернуть имя файла."""
    _init_accounts()
    _AVATARS_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(12)}.{ext}"
    (_AVATARS_DIR / name).write_bytes(data)
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute("SELECT avatar FROM accounts WHERE username = ?", (username,)).fetchone()
        conn.execute("UPDATE accounts SET avatar = ? WHERE username = ?", (name, username))
    if row and row["avatar"]:
        (_AVATARS_DIR / row["avatar"]).unlink(missing_ok=True)
    return name


def clear_avatar(username: str) -> bool:
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute("SELECT avatar FROM accounts WHERE username = ?", (username,)).fetchone()
        if not row or not row["avatar"]:
            return False
        conn.execute("UPDATE accounts SET avatar = '' WHERE username = ?", (username,))
    (_AVATARS_DIR / row["avatar"]).unlink(missing_ok=True)
    return True


def get_avatar_path(username: str) -> Path | None:
    _init_accounts()
    with _connect(_ACCOUNTS_DB) as conn:
        row = conn.execute("SELECT avatar FROM accounts WHERE username = ?", (username,)).fetchone()
    if not row or not row["avatar"]:
        return None
    path = _AVATARS_DIR / row["avatar"]
    return path if path.is_file() else None


def count_comments(product_id: int) -> int:
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        return int(conn.execute(
            "SELECT COUNT(*) FROM product_comments WHERE product_id = ? AND deleted_by = ''",
            (product_id,)).fetchone()[0])


def get_likes(product_id: int, username: str | None = None) -> tuple[int, bool]:
    """(число лайков, лайкнул ли username)."""
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM product_likes WHERE product_id = ?",
                                 (product_id,)).fetchone()[0])
        mine = bool(username) and conn.execute(
            "SELECT 1 FROM product_likes WHERE product_id = ? AND username = ?",
            (product_id, username)).fetchone() is not None
    return total, mine


def set_like(product_id: int, username: str, like: bool) -> tuple[int, bool]:
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        if like:
            conn.execute("INSERT OR IGNORE INTO product_likes (product_id, username, created_at) "
                         "VALUES (?, ?, ?)", (product_id, username, _now()))
        else:
            conn.execute("DELETE FROM product_likes WHERE product_id = ? AND username = ?",
                         (product_id, username))
    return get_likes(product_id, username)


def set_forum_flags(product_id: int, *, pinned: bool | None = None,
                    closed: bool | None = None) -> bool:
    """Модератор закрепляет тему / закрывает обсуждение."""
    _init_products()
    sets, args = [], []
    if pinned is not None:
        sets.append("forum_pinned = ?")
        args.append(int(pinned))
    if closed is not None:
        sets.append("forum_closed = ?")
        args.append(int(closed))
    if not sets:
        return False
    with _connect(_PRODUCTS_DB) as conn:
        cur = conn.execute(f"UPDATE products SET {', '.join(sets)} WHERE id = ? "
                           "AND status = 'published'", (*args, product_id))
    return bool(cur.rowcount)


def forum_topics() -> list[dict]:
    """Темы форума = товары магазина в продаже + счётчики обсуждения."""
    _init_products()
    with _connect(_PRODUCTS_DB) as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT p.id, p.name, p.category, p.tagline, p.image, p.seller, p.created_at, "
            "p.in_stock, p.forum_pinned, p.forum_closed, "
            "(SELECT COUNT(*) FROM product_comments c WHERE c.product_id = p.id "
            " AND c.deleted_by = '') AS comments, "
            "(SELECT COUNT(*) FROM product_comments c WHERE c.product_id = p.id "
            " AND c.deleted_by = '' AND c.created_at >= ?) AS recent_comments, "
            "(SELECT MAX(created_at) FROM product_comments c WHERE c.product_id = p.id "
            " AND c.deleted_by = '') AS last_comment_at, "
            "(SELECT COUNT(*) FROM product_likes l WHERE l.product_id = p.id) AS likes "
            "FROM products p WHERE p.status = 'published' ORDER BY p.id",
            (_iso(datetime.now(timezone.utc) - timedelta(days=7)),))]
    names = _display_names(r["seller"] for r in rows)
    for row in rows:
        acc = names.get(row["seller"])
        if not row["seller"]:
            row["author"] = "HAWK Corporation"
        elif acc and acc.get("account_type") == "ooo" and acc.get("company_name"):
            row["author"] = acc["company_name"]
        else:
            row["author"] = (acc or {}).get("display_name") or row["seller"]
    return rows


# ---------- аукцион ----------

AUCTION_STATUSES = {
    "active": "Идут торги",
    "sold": "Продан",
    "unsold": "Не продан",
    "cancelled": "Снят",
}
# Если ставка сделана меньше чем за столько секунд до конца — таймер продлевается.
AUCTION_SNIPE_SECONDS = 30
AUCTION_MAX_BID = 10_000_000



def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_time(value: str) -> datetime | None:
    """ISO-время от браузера (toISOString) -> aware datetime в UTC."""
    try:
        dt = datetime.fromisoformat((value or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _init_auction() -> None:
    global _auction_ready
    if _auction_ready:
        return
    with _init_lock:
        if _auction_ready:
            return
        _init_products()
        with _connect(_PRODUCTS_DB) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS auction_lots (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    name          TEXT    NOT NULL,
                    category      TEXT    NOT NULL DEFAULT '',
                    condition     TEXT    NOT NULL DEFAULT '',
                    tagline       TEXT    NOT NULL DEFAULT '',
                    description   TEXT    NOT NULL DEFAULT '',
                    image         TEXT    NOT NULL DEFAULT '',
                    start_price   INTEGER NOT NULL,
                    bid_step      INTEGER NOT NULL,
                    buyout_price  INTEGER,
                    reserve_price INTEGER,
                    user_limit    INTEGER NOT NULL DEFAULT 1,
                    starts_at     TEXT    NOT NULL,
                    ends_at       TEXT    NOT NULL,
                    created_by    TEXT    NOT NULL DEFAULT '',
                    created_at    TEXT    NOT NULL,
                    status        TEXT    NOT NULL DEFAULT 'active',
                    winner        TEXT    NOT NULL DEFAULT '',
                    final_price   INTEGER,
                    closed_at     TEXT    NOT NULL DEFAULT '',
                    close_reason  TEXT    NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS auction_bids (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    lot_id     INTEGER NOT NULL,
                    username   TEXT    NOT NULL,
                    amount     INTEGER NOT NULL,
                    created_at TEXT    NOT NULL
                );
                CREATE INDEX IF NOT EXISTS auction_bids_lot ON auction_bids (lot_id, amount);
                CREATE INDEX IF NOT EXISTS auction_bids_user ON auction_bids (username);
                CREATE TABLE IF NOT EXISTS auction_files (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    lot_id        INTEGER NOT NULL,
                    original_name TEXT    NOT NULL,
                    stored_name   TEXT    NOT NULL,
                    content_type  TEXT    NOT NULL,
                    size          INTEGER NOT NULL
                );
                """
            )
            # Демо-лотов нет: лоты создаёт администрация на /auction/create.
        _auction_ready = True


def _top_bid(conn: sqlite3.Connection, lot_id: int) -> dict | None:
    row = conn.execute(
        "SELECT id, username, amount, created_at FROM auction_bids WHERE lot_id = ? "
        "ORDER BY amount DESC, id ASC LIMIT 1", (lot_id,)).fetchone()
    return dict(row) if row else None


def _finish_lot(conn: sqlite3.Connection, lot: dict, now: str) -> None:
    """Подвести итог торгов. Деньги лидера уже заморожены (списаны при ставке)."""
    top = _top_bid(conn, lot["id"])
    reserve = lot.get("reserve_price") or 0
    if top and top["amount"] >= reserve:
        conn.execute("UPDATE auction_lots SET status = 'sold', winner = ?, final_price = ?, "
                     "closed_at = ? WHERE id = ? AND status = 'active'",
                     (top["username"], top["amount"], now, lot["id"]))
        add_order(top["username"], lot["id"], 1, top["amount"], kind="auction_win")
        log.info("Аукцион: лот №%d продан %s за %d", lot["id"], top["username"], top["amount"])
        return
    conn.execute("UPDATE auction_lots SET status = 'unsold', closed_at = ?, close_reason = ? "
                 "WHERE id = ? AND status = 'active'",
                 (now, "reserve" if top else "no_bids", lot["id"]))
    if top:
        adjust_balance(top["username"], top["amount"])
    log.info("Аукцион: лот №%d закрыт без победителя", lot["id"])


def settle_auctions() -> None:
    """Закрыть лоты, у которых вышло время. Вызывается при каждом обращении к аукциону."""
    _init_auction()
    now = _now()
    with _auction_lock:
        with _connect(_PRODUCTS_DB) as conn:
            expired = [dict(r) for r in conn.execute(
                "SELECT * FROM auction_lots WHERE status = 'active' AND ends_at <= ?", (now,))]
            for lot in expired:
                _finish_lot(conn, lot, now)


def get_lot(lot_id: int) -> dict | None:
    _init_auction()
    with _connect(_PRODUCTS_DB) as conn:
        row = conn.execute("SELECT * FROM auction_lots WHERE id = ?", (lot_id,)).fetchone()
    return dict(row) if row else None


def lot_image_url(file_id: int) -> str:
    return f"/auction/image?id={file_id}"


def get_lot_file(file_id: int) -> dict | None:
    _init_auction()
    with _connect(_PRODUCTS_DB) as conn:
        row = conn.execute("SELECT f.*, l.status FROM auction_files f JOIN auction_lots l "
                           "ON l.id = f.lot_id WHERE f.id = ?", (file_id,)).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["path"] = _AUCTION_FILES_DIR / str(item["lot_id"]) / item["stored_name"]
    return item


def get_lot_photos(lot_id: int) -> list[int]:
    _init_auction()
    with _connect(_PRODUCTS_DB) as conn:
        return [int(r["id"]) for r in conn.execute(
            "SELECT id FROM auction_files WHERE lot_id = ? ORDER BY id", (lot_id,))]


def create_lot(admin: str, data: dict, photos: list) -> int:
    """Лот от администрации. data: name, category, condition, tagline, description,
    start_price, bid_step, buyout_price, reserve_price, user_limit, starts_at, ends_at."""
    _init_auction()
    with _connect(_PRODUCTS_DB) as conn:
        lot_id = int(conn.execute(
            "INSERT INTO auction_lots (name, category, condition, tagline, description, "
            "start_price, bid_step, buyout_price, reserve_price, user_limit, starts_at, ends_at, "
            "created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (data["name"], data["category"], data["condition"], data["tagline"],
             data["description"], data["start_price"], data["bid_step"], data.get("buyout_price"),
             data.get("reserve_price"), data["user_limit"], _iso(data["starts_at"]),
             _iso(data["ends_at"]), admin, _now())).lastrowid)
        folder = _AUCTION_FILES_DIR / str(lot_id)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            first = None
            for n, f in enumerate(photos, 1):
                stored = f"{n:02d}-{secrets.token_hex(8)}.{f.ext}"
                (folder / stored).write_bytes(f.data)
                file_id = int(conn.execute(
                    "INSERT INTO auction_files (lot_id, original_name, stored_name, content_type, "
                    "size) VALUES (?, ?, ?, ?, ?)",
                    (lot_id, f.original_name, stored, f.content_type, len(f.data))).lastrowid)
                first = first or file_id
            if first:
                conn.execute("UPDATE auction_lots SET image = ? WHERE id = ?",
                             (lot_image_url(first), lot_id))
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    log.info("Аукцион: %s создал лот №%d «%s»", admin, lot_id, data["name"])
    return lot_id


def _lot_wins(conn: sqlite3.Connection, username: str, lot: dict) -> int:
    """Сколько лотов той же серии (одинаковое название) пользователь уже выиграл
    или ведёт — для «лимита на пользователя» из формы создания лота."""
    won = conn.execute("SELECT COUNT(*) FROM auction_lots WHERE winner = ? AND name = ? "
                       "AND id <> ?", (username, lot["name"], lot["id"])).fetchone()[0]
    leading = 0
    for row in conn.execute("SELECT id FROM auction_lots WHERE status = 'active' AND name = ? "
                            "AND id <> ?", (lot["name"], lot["id"])):
        top = _top_bid(conn, row["id"])
        if top and top["username"] == username:
            leading += 1
    return int(won) + leading


def place_bid(lot_id: int, username: str, amount: int) -> tuple[bool, str]:
    """Сделать ставку. Сумма замораживается (списывается с баланса); предыдущему
    лидеру его ставка возвращается. Ставка >= блиц-цены закрывает лот сразу."""
    settle_auctions()
    with _auction_lock:
        with _connect(_PRODUCTS_DB) as conn:
            row = conn.execute("SELECT * FROM auction_lots WHERE id = ?", (lot_id,)).fetchone()
            if row is None:
                return False, "Лот не найден"
            lot = dict(row)
            now_dt = datetime.now(timezone.utc)
            now = _iso(now_dt)
            if lot["status"] != "active" or lot["ends_at"] <= now:
                return False, "Торги по этому лоту уже завершены"
            if lot["starts_at"] > now:
                return False, "Торги по этому лоту ещё не начались"
            top = _top_bid(conn, lot_id)
            if top and top["username"] == username:
                return False, "Вы уже лидируете — ждите, пока вашу ставку перебьют"
            limit = int(lot.get("user_limit") or 0)
            if limit and _lot_wins(conn, username, lot) >= limit:
                return False, (f"Лимит серии «{lot['name']}»: не больше {limit} лот(ов) "
                               "на одного участника")
            buyout = lot.get("buyout_price") or 0
            min_bid = top["amount"] + lot["bid_step"] if top else lot["start_price"]
            if buyout and min_bid > buyout:
                min_bid = buyout
            if buyout and amount >= buyout:
                amount = buyout
            if amount < min_bid:
                return False, f"Минимальная ставка — {min_bid:,} $".replace(",", " ")
            if amount > AUCTION_MAX_BID:
                return False, "Слишком большая ставка"
            if adjust_balance(username, -amount) is None:
                return False, "Недостаточно средств на балансе"
            conn.execute("INSERT INTO auction_bids (lot_id, username, amount, created_at) "
                         "VALUES (?, ?, ?, ?)", (lot_id, username, amount, now))
            if top:
                adjust_balance(top["username"], top["amount"])
            ends = parse_time(lot["ends_at"])
            if ends and (ends - now_dt).total_seconds() < AUCTION_SNIPE_SECONDS:
                conn.execute("UPDATE auction_lots SET ends_at = ? WHERE id = ?",
                             (_iso(now_dt + timedelta(seconds=AUCTION_SNIPE_SECONDS)), lot_id))
            if buyout and amount >= buyout:
                lot["reserve_price"] = 0
                _finish_lot(conn, lot, now)
                return True, f"Лот выкуплен по блиц-цене {amount:,} $".replace(",", " ")
    log.info("Аукцион: ставка %d от %s на лот №%d", amount, username, lot_id)
    return True, f"Ставка {amount:,} $ принята — вы лидируете".replace(",", " ")


def cancel_lot(lot_id: int, admin: str, reason: str = "") -> bool:
    """Снять лот с торгов; замороженная ставка лидера возвращается."""
    settle_auctions()
    with _auction_lock:
        with _connect(_PRODUCTS_DB) as conn:
            cur = conn.execute(
                "UPDATE auction_lots SET status = 'cancelled', closed_at = ?, close_reason = ? "
                "WHERE id = ? AND status = 'active'", (_now(), reason[:300], lot_id))
            if not cur.rowcount:
                return False
            top = _top_bid(conn, lot_id)
    if top:
        adjust_balance(top["username"], top["amount"])
    log.info("Аукцион: лот №%d снят (%s): %s", lot_id, admin, reason)
    return True


def _lot_view(conn: sqlite3.Connection, lot: dict, username: str | None) -> dict:
    top = _top_bid(conn, lot["id"])
    stats = conn.execute(
        "SELECT COUNT(DISTINCT username) AS bidders, COUNT(*) AS bids FROM auction_bids "
        "WHERE lot_id = ?", (lot["id"],)).fetchone()
    mine = conn.execute("SELECT MAX(amount) FROM auction_bids WHERE lot_id = ? AND username = ?",
                        (lot["id"], username or "")).fetchone()[0]
    view = dict(lot)
    view.update({
        "current_price": top["amount"] if top else lot["start_price"],
        "has_bids": top is not None,
        "leader": top["username"] if top else "",
        "bidders": int(stats["bidders"]),
        "bids": int(stats["bids"]),
        "my_bid": int(mine) if mine else 0,
    })
    if lot["status"] == "sold":
        view["current_price"] = lot["final_price"]
    buyout = lot.get("buyout_price") or 0
    min_bid = view["current_price"] + lot["bid_step"] if top else lot["start_price"]
    view["min_bid"] = min(min_bid, buyout) if buyout else min_bid
    return view


def list_lots(username: str | None, recent_hours: int = 24) -> list[dict]:
    """Лоты для страницы аукциона: идущие, будущие и закрытые за последние сутки."""
    settle_auctions()
    since = _iso(datetime.now(timezone.utc) - timedelta(hours=recent_hours))
    with _connect(_PRODUCTS_DB) as conn:
        lots = [dict(r) for r in conn.execute(
            "SELECT * FROM auction_lots WHERE status = 'active' "
            "OR (status IN ('sold', 'unsold') AND closed_at >= ?) "
            "ORDER BY status <> 'active', ends_at", (since,))]
        views = [_lot_view(conn, lot, username) for lot in lots]
    names = _display_names([v["leader"] for v in views] + [v["winner"] for v in views])
    for v in views:
        for key in ("leader", "winner"):
            v[key + "_name"] = (names.get(v[key]) or {}).get("display_name") or v[key]
    return views


def get_lot_view(lot_id: int, username: str | None) -> dict | None:
    settle_auctions()
    lot = get_lot(lot_id)
    if lot is None:
        return None
    with _connect(_PRODUCTS_DB) as conn:
        view = _lot_view(conn, lot, username)
    names = _display_names([view["leader"], view["winner"]])
    for key in ("leader", "winner"):
        view[key + "_name"] = (names.get(view[key]) or {}).get("display_name") or view[key]
    return view


def user_auction_lots(username: str) -> list[dict]:
    """Лоты, где пользователь делал ставки или которые он добавил в избранное."""
    settle_auctions()
    favorites = set(get_auction_favorites(username))
    with _connect(_PRODUCTS_DB) as conn:
        bid_ids = {int(r[0]) for r in conn.execute(
            "SELECT DISTINCT lot_id FROM auction_bids WHERE username = ?", (username,))}
        ids = sorted(bid_ids | favorites, reverse=True)
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        lots = [dict(r) for r in conn.execute(
            f"SELECT * FROM auction_lots WHERE id IN ({marks})", ids)]
        views = [_lot_view(conn, lot, username) for lot in lots]
    for v in views:
        v["favorite"] = v["id"] in favorites
    order = {"active": 0, "sold": 1, "unsold": 2, "cancelled": 3}
    views.sort(key=lambda v: (order.get(v["status"], 9), v["ends_at"]))
    return views


def leading_lots(username: str) -> list[int]:
    """Активные лоты, где пользователь лидирует (его деньги заморожены)."""
    settle_auctions()
    with _connect(_PRODUCTS_DB) as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM auction_lots WHERE status = 'active'")]
        return [i for i in ids if (_top_bid(conn, i) or {}).get("username") == username]
