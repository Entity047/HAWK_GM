"""Объект HTTP-ответа и хелперы."""

from __future__ import annotations

from dataclasses import dataclass, field

STATUS_TEXT = {
    200: "OK",
    204: "No Content",
    301: "Moved Permanently",
    302: "Found",
    304: "Not Modified",
    303: "See Other",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    408: "Request Timeout",
    409: "Conflict",
    413: "Payload Too Large",
    429: "Too Many Requests",
    500: "Internal Server Error",
    502: "Bad Gateway",
    503: "Service Unavailable",
    504: "Gateway Timeout",
}

DEFAULT_CONTENT_TYPE = "text/plain; charset=utf-8"


@dataclass
class Response:
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    # Set-Cookie допускает несколько отдельных строк в одном ответе.
    cookies: list[str] = field(default_factory=list)

    # --- Хелперы-конструкторы ---

    @classmethod
    def html(cls, body: bytes | str, status: int = 200) -> "Response":
        data = body.encode("utf-8") if isinstance(body, str) else body
        return cls(status=status, headers={"Content-Type": "text/html; charset=utf-8"}, body=data)

    @classmethod
    def text(cls, body: bytes | str, status: int = 200) -> "Response":
        data = body.encode("utf-8") if isinstance(body, str) else body
        return cls(status=status, headers={"Content-Type": DEFAULT_CONTENT_TYPE}, body=data)

    @classmethod
    def redirect(cls, location: str, status: int = 302) -> "Response":
        return cls(status=status, headers={"Location": location}, body=b"")

    @classmethod
    def no_content(cls) -> "Response":
        return cls(status=204, headers={}, body=b"")

    @classmethod
    def not_found(cls, message: str = "Not Found") -> "Response":
        return cls.text(message, status=404)

    @classmethod
    def server_error(cls, message: str = "Internal Server Error") -> "Response":
        return cls.text(message, status=500)

    # --- Сборка в байты для отправки в сокет ---

    def to_bytes(self) -> bytes:
        status_line = f"HTTP/1.1 {self.status} {STATUS_TEXT.get(self.status, 'Unknown')}"

        headers = dict(self.headers)
        headers.setdefault("Content-Type", DEFAULT_CONTENT_TYPE)
        headers.setdefault("Content-Length", str(len(self.body)))
        headers.setdefault("Connection", "close")

        header_lines = [status_line]
        for name, value in headers.items():
            header_lines.append(f"{name}: {value}")

        header_lines.extend(f"Set-Cookie: {cookie}" for cookie in self.cookies)
        return ("\r\n".join(header_lines) + "\r\n\r\n").encode("latin-1") + self.body