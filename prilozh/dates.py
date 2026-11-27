"""Распознавание дат на русском, казахском и английском."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

RU_MONTHS = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6, "июл": 7,
    "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
}
KZ_MONTHS = {
    "қаңтар": 1, "ақпан": 2, "наурыз": 3, "сәуір": 4, "мамыр": 5, "маусым": 6,
    "шілде": 7, "тамыз": 8, "қыркүйек": 9, "қазан": 10, "қараша": 11, "желтоқсан": 12,
}
EN_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9,
    "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

_RU_M = r"(?:январ[ьяе]|феврал[ьяе]|марта?|апрел[ьяе]|ма[йяе]|июн[ьяе]|июл[ьяе]|августа?|сентябр[ьяе]|октябр[ьяе]|ноябр[ьяе]|декабр[ьяе])"
_KZ_M = r"(?:қаңтар|ақпан|наурыз|сәуір|мамыр|маусым|шілде|тамыз|қыркүйек|қазан|қараша|желтоқсан)[а-яәғқңөұүһі]*"
_EN_M = r"(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\.?"
_Q = r"[«»\"„“”'‘’]?"
_YEAR_SUFFIX = r"(?:\s*(?:г\.|гг\.|года|год|г(?![а-яё])|ж\.|жыл[а-яәғқңөұүһі]*|y\.))?"

DATE_PATTERNS = [
    # 01.10.2026 / 1.10.26 / 01/10/2026 / 01-10-2026 (дефис только при 4-значном годе)
    ("dmy", r"(?<![\d./])(?P<d>[0-3]?\d)\s?(?P<sep>[./])\s?(?P<m>[01]?\d)\s?(?P=sep)\s?(?P<y>(?:19|20)\d{2}|\d{2})(?![\d/])" + _YEAR_SUFFIX),
    ("dmy_dash", r"(?<![\d\-/])(?P<d>[0-3]?\d)-(?P<m>[01]?\d)-(?P<y>(?:19|20)\d{2})(?![\d\-/])" + _YEAR_SUFFIX),
    # 2026-10-01
    ("iso", r"(?<![\d\-/])(?P<y>(?:19|20)\d{2})-(?P<m>[01]\d)-(?P<d>[0-3]\d)(?![\d\-/])"),
    # «01» октября 2026 г. / 1 октября 2026 года
    ("ru", _Q + r"(?P<d>[0-3]?\d)" + _Q + r"\s*(?P<mon>" + _RU_M + r")\s*(?P<y>(?:19|20)\d{2})" + _YEAR_SUFFIX),
    # 2026 жылғы 1 қазан(дағы) / 2026 ж. «1» қазан
    ("kz", r"(?P<y>(?:19|20)\d{2})\s*(?:жылғы|ж\.)\s*" + _Q + r"(?P<d>[0-3]?\d)" + _Q + r"\s*(?P<mon>" + _KZ_M + r")"),
    # October 1, 2026 / 1 October 2026
    ("en1", r"(?P<mon>" + _EN_M + r")\s+(?P<d>[0-3]?\d)(?:st|nd|rd|th)?,?\s+(?P<y>(?:19|20)\d{2})"),
    ("en2", r"(?P<d>[0-3]?\d)(?:st|nd|rd|th)?\s+(?P<mon>" + _EN_M + r")\s+(?P<y>(?:19|20)\d{2})"),
]

DATE_RE = re.compile("|".join(f"(?P<{name}>{pat.replace('(?P<', f'(?P<{name}_')})" for name, pat in DATE_PATTERNS).replace(
    "(?P=sep)", "(?P=dmy_sep)"), re.IGNORECASE)


@dataclass
class DateMatch:
    start: int
    end: int
    raw: str
    iso: str          # ГГГГ-ММ-ДД или "" при невозможной дате
    valid: bool
    two_digit_year: bool = False

    @property
    def ddmmyyyy(self) -> str:
        return iso_to_ru(self.iso) if self.iso else self.raw


def _month_from_word(word: str) -> int:
    w = word.lower().rstrip(".")
    for k, v in KZ_MONTHS.items():
        if w.startswith(k):
            return v
    for k, v in EN_MONTHS.items():
        if w == k or (len(k) > 3 and w.startswith(k)):
            return v
    if w.startswith("ма") and (w.startswith("мая") or w.startswith("май") or w.startswith("мае")):
        return 5
    if w.startswith("март"):
        return 3
    for k, v in RU_MONTHS.items():
        if k != "ма" and w.startswith(k):
            return v
    return 0


def _year(y: str) -> tuple[int, bool]:
    yi = int(y)
    if len(y) == 2:
        return (2000 + yi if yi < 50 else 1900 + yi), True
    return yi, False


def find_dates(text: str) -> list[DateMatch]:
    out: list[DateMatch] = []
    for m in DATE_RE.finditer(text):
        name = m.lastgroup
        # lastgroup — имя внешней группы шаблона
        for pname, _ in DATE_PATTERNS:
            if m.group(pname) is not None:
                name = pname
                break
        g = lambda k: m.group(f"{name}_{k}")  # noqa: E731
        try:
            d = int(g("d"))
            if name in ("dmy", "dmy_dash", "iso"):
                mo = int(g("m"))
            else:
                mo = _month_from_word(g("mon"))
            y, two = _year(g("y"))
        except (TypeError, ValueError, IndexError):
            continue
        raw = m.group(0).strip()
        iso, valid = "", False
        try:
            iso = dt.date(y, mo, d).isoformat()
            valid = True
        except ValueError:
            iso = ""
        if name == "dmy" and not valid and mo == 0:
            continue
        out.append(DateMatch(m.start(), m.end(), raw, iso, valid, two))
    return out


def iso_to_ru(iso: str) -> str:
    if not iso:
        return ""
    y, m, d = iso.split("-")
    return f"{d}.{m}.{y}"


def parse_one(text: str) -> DateMatch | None:
    ds = find_dates(text)
    return ds[0] if ds else None


def to_date(iso: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
