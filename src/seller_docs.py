"""Документы для регистрации продавца: какие нужны и как проверяются.

Список документов совпадает с DOC_CONFIG на странице seller_register.html
(там ИП называется 'ip', здесь — 'ep', как в базе).
"""

from __future__ import annotations

from dataclasses import dataclass

from src.multipart import UploadedFile

MAX_FILE_BYTES = 20 * 1024 * 1024      # один файл
MAX_TOTAL_BYTES = 50 * 1024 * 1024     # все файлы заявки вместе
MAX_FILES = 20


@dataclass(frozen=True)
class DocRule:
    id: str
    name: str
    required: bool
    max_files: int


DOC_RULES: dict[str, tuple[DocRule, ...]] = {
    "self": (
        DocRule("passport", "Паспорт", True, 2),
        DocRule("npd_status", "Справка о статусе НПД", True, 2),
        DocRule("bank", "Банковские реквизиты", True, 1),
        DocRule("origin", "Подтверждение происхождения товара", False, 3),
    ),
    "ep": (
        DocRule("passport", "Паспорт", True, 2),
        DocRule("egrip", "Лист записи ЕГРИП", True, 1),
        DocRule("bank", "Банковские реквизиты", True, 1),
        DocRule("signature", "Образец подписи", False, 1),
    ),
    "ooo": (
        DocRule("charter", "Устав", True, 10),
        DocRule("egrul", "Лист записи ЕГРЮЛ", True, 1),
        DocRule("director_order", "Решение/приказ о назначении директора", True, 1),
        DocRule("director_passport", "Паспорт директора", True, 2),
        DocRule("bank", "Банковские реквизиты", True, 1),
        DocRule("power_of_attorney", "Доверенность", False, 1),
    ),
}

FIELD_PREFIX = "doc_"   # файл документа passport приходит в поле doc_passport


def doc_name(kind: str, doc_id: str) -> str:
    for rule in DOC_RULES.get(kind, ()):
        if rule.id == doc_id:
            return rule.name
    for rules in DOC_RULES.values():
        for rule in rules:
            if rule.id == doc_id:
                return rule.name
    return doc_id


def sniff(data: bytes) -> tuple[str, str] | None:
    """Определить формат по содержимому: (content-type, расширение) или None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if b"%PDF-" in data[:1024]:
        return "application/pdf", "pdf"
    return None


@dataclass
class CheckedFile:
    doc_id: str
    original_name: str
    content_type: str
    ext: str
    data: bytes


def validate(kind: str, files: list[UploadedFile]) -> tuple[str, list[CheckedFile]]:
    """Проверить файлы заявки. Вернуть ("", файлы) или (текст ошибки, [])."""
    rules = {r.id: r for r in DOC_RULES.get(kind, ())}
    if not rules:
        return "Выберите статус: самозанятый, ИП или ООО", []
    if len(files) > MAX_FILES:
        return f"Слишком много файлов (максимум {MAX_FILES})", []
    if sum(len(f.data) for f in files) > MAX_TOTAL_BYTES:
        return "Файлы вместе больше 50 МБ — уменьшите сканы", []

    checked: list[CheckedFile] = []
    counts: dict[str, int] = {}
    for f in files:
        doc_id = f.field[len(FIELD_PREFIX):] if f.field.startswith(FIELD_PREFIX) else ""
        rule = rules.get(doc_id)
        label = f.filename or "без имени"
        if rule is None:
            return f"Файл «{label}» не относится ни к одному документу", []
        if not f.data:
            return f"Файл «{label}» пустой", []
        if len(f.data) > MAX_FILE_BYTES:
            return f"Файл «{label}» больше 20 МБ", []
        kind_ext = sniff(f.data)
        if kind_ext is None:
            return f"Файл «{label}» не похож на JPG, PNG или PDF", []
        counts[doc_id] = counts.get(doc_id, 0) + 1
        if counts[doc_id] > rule.max_files:
            return f"«{rule.name}»: не больше {rule.max_files} файл(ов)", []
        name = (f.filename or f"{doc_id}.{kind_ext[1]}").replace("/", "_").replace("\\", "_")[:150]
        checked.append(CheckedFile(doc_id, name, kind_ext[0], kind_ext[1], f.data))

    missing = [r.name for r in rules.values() if r.required and not counts.get(r.id)]
    if missing:
        return "Загрузите обязательные документы: " + ", ".join(missing), []
    return "", checked
