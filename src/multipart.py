"""Разбор тела multipart/form-data (загрузка файлов без сторонних библиотек)."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class UploadedFile:
    field: str          # имя поля формы
    filename: str       # имя файла у пользователя (только для показа)
    content_type: str   # тип, который заявил браузер (не доверяем)
    data: bytes


_BOUNDARY_RE = re.compile(r'boundary=(?:"([^"]+)"|([^;\s]+))', re.I)


def _param(header: str, name: str) -> str | None:
    """Значение параметра name="..." из Content-Disposition."""
    m = re.search(r'(?:^|;)\s*' + re.escape(name) + r'="((?:[^"\\]|\\.)*)"', header, re.I)
    if m is None:
        m = re.search(r'(?:^|;)\s*' + re.escape(name) + r'=([^;\s]+)', header, re.I)
    if m is None:
        return None
    # Браузеры кодируют кавычки и переводы строк в имени файла как %22, %0A, %0D.
    value = m.group(1).replace('\\"', '"')
    return value.replace("%22", '"').replace("%0A", " ").replace("%0D", " ")


def is_multipart(content_type: str) -> bool:
    return content_type.lower().startswith("multipart/form-data")


def parse(body: bytes, content_type: str) -> tuple[dict[str, str], list[UploadedFile]]:
    """Вернуть (обычные поля, файлы). ValueError — если тело испорчено."""
    if not is_multipart(content_type):
        raise ValueError("Ожидается multipart/form-data")
    m = _BOUNDARY_RE.search(content_type)
    if not m:
        raise ValueError("В Content-Type нет boundary")
    boundary = b"--" + (m.group(1) or m.group(2)).encode("latin-1")

    fields: dict[str, str] = {}
    files: list[UploadedFile] = []
    chunks = body.split(boundary)
    if len(chunks) < 2:
        raise ValueError("Пустое multipart-тело")
    closed = False
    for part in chunks[1:]:
        if part.startswith(b"--"):
            closed = True
            break
        if part.startswith(b"\r\n"):
            part = part[2:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        head, sep, data = part.partition(b"\r\n\r\n")
        if not sep:
            raise ValueError("Испорченная часть multipart")
        headers: dict[str, str] = {}
        for line in head.split(b"\r\n"):
            key, _, value = line.decode("utf-8", errors="replace").partition(":")
            headers[key.strip().lower()] = value.strip()
        disposition = headers.get("content-disposition", "")
        name = _param(disposition, "name")
        if name is None:
            raise ValueError("Часть multipart без имени поля")
        filename = _param(disposition, "filename")
        if filename is None:
            fields[name] = data.decode("utf-8", errors="replace")
        elif filename or data:
            files.append(UploadedFile(name, filename, headers.get("content-type", ""), data))
    if not closed:
        raise ValueError("multipart-тело обрезано")
    return fields, files
