"""Объект HTTP-запроса."""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit


@dataclass
class Request:
    """Разобранный HTTP-запрос."""
    method: str
    path: str
    query: dict[str, list[str]] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    cookies: dict[str, str] = field(default_factory=dict)
    # IP-адрес клиента. Заполняет сервер после разбора запроса.
    client_ip: str = ""

    # --- Удобные хелперы ---

    def header(self, name: str, default: str = "") -> str:
        return self.headers.get(name.lower(), default)

    def query_get(self, name: str, default: str | None = None) -> str | None:
        values = self.query.get(name)
        return values[0] if values else default

    def cookie(self, name: str, default: str | None = None) -> str | None:
        return self.cookies.get(name, default)

    @property
    def user_agent(self) -> str:
        return self.header("user-agent")

    @classmethod
    def from_raw(cls, raw: bytes) -> "Request":
        head, _, body = raw.partition(b"\r\n\r\n")
        lines = head.split(b"\r\n")

        request_line = lines[0].decode("latin-1")
        parts = request_line.split(" ")
        if len(parts) != 3:
            raise ValueError(f"Некорректная request line: {request_line!r}")
        method, target, _version = parts

        split = urlsplit(target)
        path = split.path or "/"
        query = parse_qs(split.query, keep_blank_values=True)

        headers: dict[str, str] = {}
        for line in lines[1:]:
            if not line:
                continue
            name, sep, value = line.partition(b":")
            if not sep:
                continue
            headers[name.decode("latin-1").strip().lower()] = value.decode("latin-1").strip()

        # Разбор Cookie
        cookies: dict[str, str] = {}
        raw_cookie = headers.get("cookie", "")
        for chunk in raw_cookie.split(";"):
            chunk = chunk.strip()
            if not chunk:
                continue
            name, sep, value = chunk.partition("=")
            if sep:
                cookies[name.strip()] = value.strip()

        return cls(method=method, path=path, query=query, headers=headers, body=body, cookies=cookies)