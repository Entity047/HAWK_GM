"""Страница ошибки 503 «Сервис недоступен».

Шаблон: html_global/503.html и html_mobile/503.html.
Предпросмотр: /error/503. Вызвать из обработчика:
    from src.errors import HTTPError
    raise HTTPError(503, "пояснение для пользователя")
"""

from src import errors

STATUS = 503


def handler(request):
    return errors.render(request, STATUS, "Предпросмотр страницы ошибки")


errors.register_preview(STATUS)
