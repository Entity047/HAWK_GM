"""Страница ошибки 405 «Метод не поддерживается».

Шаблон: html_global/405.html и html_mobile/405.html.
Предпросмотр: /error/405. Вызвать из обработчика:
    from src.errors import HTTPError
    raise HTTPError(405, "пояснение для пользователя")
"""

from src import errors

STATUS = 405


def handler(request):
    return errors.render(request, STATUS, "Предпросмотр страницы ошибки")


errors.register_preview(STATUS)
