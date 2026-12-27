"""Страница ошибки 404 «Не найдено».

Шаблон: html_global/404.html и html_mobile/404.html.
Предпросмотр: /error/404. Вызвать из обработчика:
    from src.errors import HTTPError
    raise HTTPError(404, "пояснение для пользователя")
"""

from src import errors

STATUS = 404


def handler(request):
    return errors.render(request, STATUS, "Предпросмотр страницы ошибки")


errors.register_preview(STATUS)
