"""
HAWK — точка входа.

Запуск сервера на 0.0.0.0:4567. Вся логика — в src/.
main.py намеренно тонкий: конфиг + запуск + пара служебных маршрутов.
"""

import asyncio
import importlib
import logging

from src import router
from src.auth import get_current_user
from src.request import Request
from src.response import Response
from src.server import serve

# --- Конфигурация ---
HOST = "0.0.0.0"
PORT = 4567

# True  — HTML читается с диска на каждый запрос (правки видны без рестарта).
# False — HTML кэшируется в памяти при первом чтении (как в проде).
DEV_HOT_RELOAD = True

# Сколько секунд ждать обработчик страницы, прежде чем ответить 504.
HANDLER_TIMEOUT = 15.0

# Режим обслуживания: создайте пустой файл MAINTENANCE рядом с main.py —
# сайт будет отвечать страницей 503, пока файл не удалён (перезапуск не нужен).

# --- Регистрация страниц ---
import src.login          # noqa: F401  (/login, /logout)
import src.register       # noqa: F401  (/register)
import src.about_us       # noqa: F401  (/about_us)
import src.forum          # noqa: F401  (/forum)
import src.marketplace    # noqa: F401  (/marketplace)
import src.auction        # noqa: F401  (/auction)
import src.profile        # noqa: F401  (/profile)
import src.shopping_cart  # noqa: F401  (/shopping_cart, /cart)
import src.checkout       # noqa: F401  (/checkout)
import src.cart           # noqa: F401  (/cart/add, /cart/remove, /cart/delete, /cart/clear)
import src.topup          # noqa: F401  (/topup — пополнение через тестовый банк Hawk-Corp)
import src.moderation     # noqa: F401  (/moderation — проверка заявок и документов продавцов)
import src.product_create # noqa: F401  (/product/create, /my_products — товары продавцов)
import src.forum_item     # noqa: F401  (/product?id=N — карточка товара, комментарии, лайки)
import src.create_lot     # noqa: F401  (/auction/create — лоты аукциона от администрации)
import src.support        # noqa: F401  (/support — обращения в поддержку из профиля)
import src.static         # noqa: F401  (/static/products/*.jpg — фото товаров HAWK)

# Страницы ошибок: src/400.py … src/504.py регистрируют предпросмотр /error/<код>.
# Имена модулей начинаются с цифры, поэтому подключаем через importlib.
for _code in (400, 403, 404, 405, 429, 500, 502, 503, 504):
    importlib.import_module(f"src.{_code}")


# --- Служебные маршруты ---

def _root(request: Request) -> Response:
    """Корень: неавторизованных — на /login, авторизованных — на /about_us."""
    if get_current_user(request) is None:
        return Response.redirect("/login")
    return Response.redirect("/about_us")


def _favicon(request: Request) -> Response:
    return Response.no_content()


router.register("/", _root)
router.register("/favicon.ico", _favicon)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-7s  %(name)s  %(message)s",
        datefmt="%H:%M:%S",
    )
    log = logging.getLogger("hawk.main")
    log.info("HAWK terminal starting on http://%s:%d  (hot_reload=%s)",
             HOST, PORT, DEV_HOT_RELOAD)
    try:
        asyncio.run(serve(HOST, PORT))
    except KeyboardInterrupt:
        log.info("Остановлено пользователем.")


if __name__ == "__main__":
    main()