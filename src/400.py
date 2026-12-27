"""Страница ошибки 400 «Неверный запрос».

Шаблон: html_global/400.html и html_mobile/400.html.
Предпросмотр: /error/400. Вызвать из обработчика:
    from src.errors import HTTPError
    raise HTTPError(400, "пояснение для пользователя")
"""

from src import errors

STATUS = 400


def handler(request):
    return errors.render(request, STATUS, "Предпросмотр страницы ошибки")


errors.register_preview(STATUS)
