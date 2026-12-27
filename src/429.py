"""Страница ошибки 429 «Слишком много запросов».

Шаблон: html_global/429.html и html_mobile/429.html.
Предпросмотр: /error/429. Вызвать из обработчика:
    from src.errors import HTTPError
    raise HTTPError(429, "пояснение для пользователя")
"""

from src import errors

STATUS = 429


def handler(request):
    return errors.render(request, STATUS, "Предпросмотр страницы ошибки")


errors.register_preview(STATUS)
