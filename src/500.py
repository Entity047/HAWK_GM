"""Страница ошибки 500 «Ошибка сервера».

Шаблон: html_global/500.html и html_mobile/500.html.
Предпросмотр: /error/500. Вызвать из обработчика:
    from src.errors import HTTPError
    raise HTTPError(500, "пояснение для пользователя")
"""

from src import errors

STATUS = 500


def handler(request):
    return errors.render(request, STATUS, "Предпросмотр страницы ошибки")


errors.register_preview(STATUS)
