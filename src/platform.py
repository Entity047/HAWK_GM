"""Выбор комплекта HTML для браузера, отправившего запрос."""

from __future__ import annotations

from src.request import Request
from src.response import Response

_LAYOUTS = ("mobile", "global")
_PREFERENCE = "hawk_layout"
_MOBILE_PLATFORMS = {"android", "ios", "ipados"}
_DESKTOP_PLATFORMS = {"windows", "macos", "linux", "chrome os"}
_MOBILE_MARKERS = (
    "mobile", "android", "iphone", "ipad", "ipod", "tablet", "kindle", "silk/",
    "windows phone", "opera mini", "opera mobi", "blackberry",
)

# iPadOS может представляться как macOS. Запоминаем поддержку мультитача
# только для этого неоднозначного случая. Повторяем только GET и лишь после
# успешной записи cookie, чтобы отключённые cookie не вызывали цикл загрузки.
_TOUCH_PROBE = b"""<script>
(() => {
    if (navigator.maxTouchPoints > 1 && navigator.cookieEnabled) {
        const marker = 'hawk_mac_touch=1';
        const marked = () => document.cookie.split(';').some(c => c.trim() === marker);
        if (!marked()) {
            document.cookie = marker + '; Path=/; SameSite=Lax';
            if (marked()) location.reload();
        }
    }
})();
</script>"""


def _preference(request: Request) -> str | None:
    override = request.query_get("platform")
    if override == "auto":
        return None
    if override in _LAYOUTS:
        return override
    cookie = request.cookie(_PREFERENCE)
    return cookie if cookie in _LAYOUTS else None


def _mac_desktop_agent(request: Request) -> bool:
    return "macintosh" in request.user_agent.lower()


def detect(request: Request) -> str:
    """Телефоны и распознаваемые планшеты получают mobile, остальные — global."""
    preference = _preference(request)
    if preference:
        return preference

    os_name = request.header("sec-ch-ua-platform").strip('"').lower()
    if request.header("sec-ch-ua-mobile") == "?1" or os_name in _MOBILE_PLATFORMS:
        return "mobile"
    if _mac_desktop_agent(request) and request.cookie("hawk_mac_touch") == "1":
        return "mobile"
    if os_name in _DESKTOP_PLATFORMS:
        return "global"

    ua = request.user_agent.lower()
    return "mobile" if any(marker in ua for marker in _MOBILE_MARKERS) else "global"


def apply_layout(request: Request, response: Response) -> Response:
    """Сохранить ручной выбор в этом браузере, в том числе при редиректе."""
    override = request.query_get("platform")
    if override in _LAYOUTS:
        response.cookies.append(f"{_PREFERENCE}={override}; Path=/; HttpOnly; SameSite=Lax")
    elif override == "auto":
        response.cookies.append(f"{_PREFERENCE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")

    if response.headers.get("Content-Type", "").startswith("text/html"):
        response.headers["Vary"] = "User-Agent, Sec-CH-UA-Mobile, Sec-CH-UA-Platform, Cookie"
        if (request.method == "GET" and _mac_desktop_agent(request)
                and not _preference(request) and detect(request) == "global"):
            response.body = response.body.replace(b"</head>", _TOUCH_PROBE + b"</head>", 1)

    response.headers.setdefault("Cache-Control", "private, no-store")
    return response
