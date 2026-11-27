"""Имена папок и файлов пакета (раздел 8.2): шаблоны, пропуск пустых реквизитов, запрещённые символы,
зарезервированные имена, длина имени и пути, дубликаты, транслитерация."""
from __future__ import annotations

import re

from . import doctypes
from .dates import iso_to_ru
from .listing import sanitize_component

PH_RE = re.compile(r"\{([^{}]+)\}")


def _units(template: str) -> list[str]:
    """Разбить шаблон на единицы по «_»; литерал без поля присоединяется к следующей единице («от_{Дата}»)."""
    raw = template.split("_")
    units: list[str] = []
    carry = ""
    for tok in raw:
        if not tok:
            continue
        if PH_RE.search(tok):
            units.append((carry + "_" if carry else "") + tok)
            carry = ""
        else:
            carry = (carry + "_" + tok) if carry else tok
    if carry:
        units.append(carry)
    return units


def render(template: str, values: dict, spaces_to_underscore: bool = True, do_translit: bool = False) -> str:
    out = []
    for u in _units(template):
        keys = PH_RE.findall(u)
        if keys and all(not str(values.get(k, "") or "").strip() for k in keys):
            continue
        s = PH_RE.sub(lambda m: str(values.get(m.group(1), "") or ""), u)
        out.append(s)
    name = "_".join(out)
    return sanitize_component(name, spaces_to_underscore, do_translit)


def doc_values(d: dict | None, item_no: str, seq: str, short: str) -> dict:
    if not d:
        return {"Пункт": item_no, "Порядковый": seq, "Вид": short, "Номер": "", "Дата": "", "Короткое": short}
    dt = doctypes.by_id(d["type_id"])
    own = [n["num"] for n in d.get("numbers", []) if n["kind"] in ("own", "alt")]
    vid = dt.short
    if d.get("flags", {}).get("no_requisites"):
        vid = short
    elif d.get("qualifier") and d["type_id"] in ("dogovor", "akt", "dogovor_obesp", "spravka", "zaklyuchenie", "protokol"):
        q = [w for w in re.findall(r"[А-Яа-яЁё]{4,}", d["qualifier"]) if w.lower() not in ("истца", "ответчика")][:1]
        if q:
            vid = f"{dt.short}_{q[0]}"
    return {"Пункт": item_no, "Порядковый": seq, "Вид": vid, "Номер": own[0] if own else "",
            "Дата": iso_to_ru(d.get("date", "")), "Короткое": short}


def fit_length(name: str, ext: str, max_name: int, max_path_left: int) -> str:
    """Сократить описательную часть, сохранив номер пункта, номер и дату документа."""
    limit = min(max_name, max_path_left) - len(ext)
    if len(name) <= limit:
        return name
    m = re.match(r"^(\d+(?:-\d+)?)_(.*)$", name)
    prefix, rest = (m.group(1) + "_", m.group(2)) if m else ("", name)
    keep = ""
    km = re.search(r"(_?№[^_]+)?(_от_\d{2}\.\d{2}\.\d{4})?$", rest)
    if km and km.group(0):
        keep = km.group(0)
        rest = rest[: len(rest) - len(keep)]
    room = limit - len(prefix) - len(keep)
    if room < 6:
        return (prefix + keep.lstrip("_"))[:limit].rstrip("._ ")
    return (prefix + rest[:room].rstrip("._ ") + keep)[:limit]


def unique(name: str, ext: str, used: set[str]) -> str:
    cand = name
    k = 2
    while (cand + ext).lower() in used:
        cand = f"{name}_{k}"
        k += 1
    used.add((cand + ext).lower())
    return cand


def pad(n: int, total: int) -> str:
    return str(n).zfill(3 if total >= 100 else 2)
