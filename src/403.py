"""Страница ошибки 403 «Доступ запрещён».

Шаблон: html_global/403.html и html_mobile/403.html.
Предпросмотр: /error/403. Вызвать из обработчика:
    from src.errors import HTTPError
    raise HTTPError(403, "пояснение для пользователя")
"""

from src import errors

STATUS = 403


def handler(request):
    return errors.render(request, STATUS, "Предпросмотр страницы ошибки")


errors.register_preview(STATUS)
