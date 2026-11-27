"""Словарь видов документов: поиск упоминаний вида в тексте и определение вида файла по заголовку."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import config


@dataclass
class DocType:
    id: str
    name: str
    plural: str
    group: str
    order: int
    short: str
    needs_req: bool
    ru: list[re.Pattern] = field(default_factory=list)
    kk: list[re.Pattern] = field(default_factory=list)
    title: list[re.Pattern] = field(default_factory=list)


@dataclass
class TypeMatch:
    start: int
    end: int
    type: DocType
    text: str
    kk: bool = False


_TYPES: list[DocType] | None = None
_BY_ID: dict[str, DocType] = {}

UNKNOWN = DocType("prochee", "Документ", "Документы", "prochee", 9, "Документ", True)


def reset() -> None:
    global _TYPES
    _TYPES = None
    _BY_ID.clear()


def types() -> list[DocType]:
    global _TYPES
    if _TYPES is None:
        data = config.load("doctypes")
        out = []
        for t in data.get("types", []):
            def comp(lst, flags=re.IGNORECASE):
                res = []
                for p in lst or []:
                    try:
                        res.append(re.compile(r"(?<![\w-])" + p if not p.startswith(("\\b", "(?<")) else p, flags))
                    except re.error:
                        pass
                return res
            dt = DocType(
                id=t["id"], name=t.get("name", t["id"]), plural=t.get("plural", t.get("name", "")),
                group=t.get("group", "prochee"), order=int(t.get("order", 5)),
                short=t.get("short", t.get("name", "Документ")).replace(" ", "_"),
                needs_req=bool(t.get("needs_req", True)),
                ru=comp(t.get("ru")), kk=comp(t.get("kk")),
                title=comp(t.get("title"), 0),
            )
            out.append(dt)
        _TYPES = out
        _BY_ID.clear()
        _BY_ID.update({t.id: t for t in out})
    return _TYPES


def by_id(type_id: str) -> DocType:
    types()
    return _BY_ID.get(type_id, UNKNOWN)


def find_types(text: str) -> list[TypeMatch]:
    """Все упоминания видов документов; при пересечении остаётся более длинное (или более раннее в словаре)."""
    found: list[tuple[int, int, int, DocType, bool]] = []
    for prio, t in enumerate(types()):
        for kk, pats in ((False, t.ru), (True, t.kk)):
            for p in pats:
                for m in p.finditer(text):
                    if m.end() > m.start():
                        found.append((m.start(), m.end(), prio, t, kk))
    # длиннее — лучше; при равной длине — раньше в словаре
    found.sort(key=lambda x: (-(x[1] - x[0]), x[2], x[0]))
    taken: list[tuple[int, int]] = []
    out: list[TypeMatch] = []
    for s, e, _prio, t, kk in found:
        if any(s < te and ts < e for ts, te in taken):
            continue
        taken.append((s, e))
        out.append(TypeMatch(s, e, t, text[s:e], kk))
    out.sort(key=lambda m: m.start)
    return out


def detect_title(head: str) -> DocType | None:
    """Вид документа по заголовку файла (первые строки).

    Приоритет: более ранняя строка → более длинное совпадение → начало строки. Строка «Исх. № …» — слабый признак
    письма: используется, только если другого заголовка (ПРЕТЕНЗИЯ, УВЕДОМЛЕНИЕ…) в шапке нет."""
    lines = [ln.strip() for ln in head.splitlines() if ln.strip()][:25]
    cands: list[tuple[tuple, DocType]] = []
    variants = []
    for idx, ln in enumerate(lines):
        variants.append((idx, ln))
        if idx + 1 < len(lines) and len(ln) < 60:
            variants.append((idx, ln + " " + lines[idx + 1]))
    for idx, ln in variants:
        up = ln.upper()
        letters = [c for c in ln if c.isalpha()]
        upper_ratio = sum(c.isupper() for c in letters) / max(1, len(letters))
        is_title_like = len(ln) <= 120 and upper_ratio >= 0.5
        for prio, t in enumerate(types()):
            for p in t.title:
                m = p.search(up)
                if not m:
                    continue
                if not (is_title_like or re.search(r"(?:№|N)\s*\S*\d", ln)):
                    continue
                weak = t.id == "pismo"
                # заголовок — в начале строки; «… по договору займа» в середине строки — не заголовок
                if not weak and (m.start() > 25 or (not is_title_like and m.start() > 3)):
                    continue
                key = (1 if weak else 0, idx, -(m.end() - m.start()), m.start(), prio)
                cands.append((key, t))
                break
    if not cands:
        return None
    cands.sort(key=lambda x: x[0])
    strong = [c for c in cands if c[0][0] == 0 and c[0][1] <= 12]
    best = (strong[0] if strong else cands[0])[1]
    # «ПОСТАНОВЛЕНИЕ», «РЕШЕНИЕ», «ОПРЕДЕЛЕНИЕ» в шапке суда — судебный акт, а не акт органа
    if best.id in ("postanovlenie", "postanovlenie_akimata", "reshenie", "prikaz") and COURT_HEAD_RE.search("\n".join(lines[:14])):
        return by_id("sud_akt")
    return best


COURT_HEAD_RE = re.compile(r"\bсуд\w*|\bСУД\w*|коллеги\w*|КОЛЛЕГИ\w*|\bСМЭС\b|\bСМАС\b|\bСМАП\b|\bСМУС\b|ИМЕНЕМ\s+РЕСПУБЛИКИ|именем\s+Республики|\bсот\w*|\bСОТ\w*|Дело\s*№|ДЕЛО\s*№|Іс\s*№")


def name_with_number_hint(type_id: str) -> str:
    return by_id(type_id).name
