"""Страница ошибки 502 «Ошибка шлюза».

Шаблон: html_global/502.html и html_mobile/502.html.
Предпросмотр: /error/502. Вызвать из обработчика:
    from src.errors import HTTPError
    raise HTTPError(502, "пояснение для пользователя")
"""

from src import errors

STATUS = 502


def handler(request):
    return errors.render(request, STATUS, "Предпросмотр страницы ошибки")


errors.register_preview(STATUS)
