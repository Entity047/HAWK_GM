"""Проверка реквизитов: ИНН, ОГРН, ОГРНИП, КПП, телефон, ФИО.

Все функции возвращают (нормализованное значение, текст ошибки).
Ошибка — пустая строка, если всё в порядке.
"""

from __future__ import annotations

import re

_INN10_WEIGHTS = (2, 4, 10, 3, 5, 9, 4, 6, 8)
_INN11_WEIGHTS = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
_INN12_WEIGHTS = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
_KPP_RE = re.compile(r"^\d{4}[\dA-Z]{2}\d{3}$")
_NAME_RE = re.compile(r"^[A-Za-zА-Яа-яЁё' .\-]+$")


def _digits(value: str) -> str:
    return re.sub(r"[\s\-]", "", value or "")


def _control(digits: str, weights: tuple[int, ...]) -> int:
    return sum(int(d) * w for d, w in zip(digits, weights)) % 11 % 10


def check_inn(value: str, length: int) -> tuple[str, str]:
    """ИНН юрлица — 10 цифр, ИНН физлица/ИП/самозанятого — 12 цифр."""
    inn = _digits(value)
    if not inn:
        return inn, "Укажите ИНН"
    if not inn.isdigit() or len(inn) != length:
        return inn, f"ИНН должен состоять из {length} цифр"
    if length == 10:
        ok = _control(inn, _INN10_WEIGHTS) == int(inn[9])
    else:
        ok = (_control(inn, _INN11_WEIGHTS) == int(inn[10])
              and _control(inn, _INN12_WEIGHTS) == int(inn[11]))
    return inn, "" if ok else "ИНН не прошёл проверку контрольного числа"


def check_ogrn(value: str) -> tuple[str, str]:
    """ОГРН юрлица: 13 цифр, начинается с 1 или 5."""
    ogrn = _digits(value)
    if not ogrn:
        return ogrn, "Укажите ОГРН"
    if not ogrn.isdigit() or len(ogrn) != 13:
        return ogrn, "ОГРН должен состоять из 13 цифр"
    if ogrn[0] not in "15":
        return ogrn, "ОГРН юрлица начинается с 1 или 5"
    if int(ogrn[:12]) % 11 % 10 != int(ogrn[12]):
        return ogrn, "ОГРН не прошёл проверку контрольного числа"
    return ogrn, ""


def check_ogrnip(value: str) -> tuple[str, str]:
    """ОГРНИП: 15 цифр, начинается с 3."""
    ogrn = _digits(value)
    if not ogrn:
        return ogrn, "Укажите ОГРНИП"
    if not ogrn.isdigit() or len(ogrn) != 15:
        return ogrn, "ОГРНИП должен состоять из 15 цифр"
    if ogrn[0] != "3":
        return ogrn, "ОГРНИП начинается с 3"
    if int(ogrn[:14]) % 13 % 10 != int(ogrn[14]):
        return ogrn, "ОГРНИП не прошёл проверку контрольного числа"
    return ogrn, ""


def check_kpp(value: str) -> tuple[str, str]:
    kpp = _digits(value).upper()
    if not kpp:
        return kpp, "Укажите КПП"
    if not _KPP_RE.match(kpp):
        return kpp, "КПП — 9 символов: 4 цифры, 2 цифры или буквы, 3 цифры"
    return kpp, ""


def check_phone(value: str) -> tuple[str, str]:
    raw = (value or "").strip()
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return raw, "Укажите телефон"
    if not 10 <= len(digits) <= 15 or re.search(r"[^\d\s()+\-]", raw):
        return raw, "Телефон указан неверно"
    return raw, ""


def check_person_name(value: str, label: str = "ФИО") -> tuple[str, str]:
    name = " ".join((value or "").split())
    if not name:
        return name, f"Укажите {label}"
    if len(name) > 120 or not _NAME_RE.match(name) or len(name.split()) < 2:
        return name, f"{label}: укажите фамилию и имя буквами"
    return name, ""


def check_company(value: str) -> tuple[str, str]:
    name = " ".join((value or "").split())
    if len(name) < 3:
        return name, "Укажите наименование организации"
    if len(name) > 200:
        return name, "Наименование слишком длинное"
    return name, ""


def check_passport(value: str) -> tuple[str, str]:
    """Серия и номер паспорта РФ: 10 цифр (пробелы допускаются)."""
    digits = re.sub(r"\s", "", value or "")
    if not digits:
        return digits, "Укажите серию и номер паспорта"
    if not digits.isdigit() or len(digits) != 10:
        return digits, "Серия и номер паспорта — 10 цифр"
    return digits, ""


def mask_passport(digits: str) -> str:
    """В базу пишем только последние 4 цифры."""
    return f"паспорт •• •• ••{digits[-4:]}" if len(digits) >= 4 else ""


LEGAL_TYPES = ("self", "ep", "ooo")


def validate_requisites(kind: str, form: dict[str, str]) -> tuple[str, dict[str, str]]:
    """Проверить реквизиты самозанятого / ИП / ООО.

    Вернуть ("", данные) или (текст ошибки, {}).
    """
    if kind not in LEGAL_TYPES:
        return "Выберите статус: самозанятый, ИП или ООО", {}
    data: dict[str, str] = {}

    if kind == "ooo":
        data["company_name"], err = check_company(form.get("company_name", ""))
        if err:
            return err, {}

    label = "ФИО контактного лица" if kind == "ooo" else "ФИО"
    data["full_name"], err = check_person_name(form.get("full_name", ""), label)
    if err:
        return err, {}

    data["inn"], err = check_inn(form.get("inn", ""), 10 if kind == "ooo" else 12)
    if err:
        return err, {}

    if kind == "ooo":
        data["kpp"], err = check_kpp(form.get("kpp", ""))
        if err:
            return err, {}
        data["ogrn"], err = check_ogrn(form.get("ogrn", ""))
        if err:
            return err, {}
    elif kind == "ep":
        data["ogrn"], err = check_ogrnip(form.get("ogrn", ""))
        if err:
            return err, {}

    data["phone"], err = check_phone(form.get("phone", ""))
    if err:
        return err, {}
    return "", data

