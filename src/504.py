"""Страница ошибки 504 «Таймаут шлюза».

Шаблон: html_global/504.html и html_mobile/504.html.
Предпросмотр: /error/504. Вызвать из обработчика:
    from src.errors import HTTPError
    raise HTTPError(504, "пояснение для пользователя")
"""

from src import errors

STATUS = 504


def handler(request):
    return errors.render(request, STATUS, "Предпросмотр страницы ошибки")


errors.register_preview(STATUS)
