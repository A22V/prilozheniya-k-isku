"""Нормализация текста и номеров документов."""
from __future__ import annotations

import re
import unicodedata

DASHES = "‐‑‒–—―−﹘﹣－"
SPACES = "            　"
_DASH_RE = re.compile("[" + DASHES + "]")
_SPACE_RE = re.compile("[" + SPACES + "]")

# Латинские и кириллические «двойники» → латиница (для сравнения номеров)
_HOMO = str.maketrans({
    "А": "A", "В": "B", "С": "C", "Е": "E", "Н": "H", "К": "K", "М": "M", "О": "O",
    "Р": "P", "Т": "T", "Х": "X", "У": "Y", "І": "I", "Ѕ": "S", "Ј": "J",
})
# OCR-путаница для нечёткого сравнения
_OCR_FUZZY = str.maketrans({"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "|": "1",
                            "З": "3", "Б": "6", "S": "5", "B": "8", "Z": "2", "G": "6"})

KZ_LETTERS = "әғқңөұүһіӘҒҚҢӨҰҮҺІ"
WORD = r"[A-Za-zА-Яа-яЁё" + KZ_LETTERS + r"]"


def clean_spaces(text: str) -> str:
    text = text.replace("­", "").replace("​", "").replace("﻿", "")
    return _SPACE_RE.sub(" ", text)


def prepare_text(text: str) -> str:
    """Подготовка текста к поиску ссылок: пробелы, склейка переносов внутри номеров и дат.

    Длина строки при этом может меняться, поэтому позиции ссылок считаются по подготовленному тексту.
    """
    t = clean_spaces(text)
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    # «№ 16-01-⏎25/456», «от 07.10.⏎2025», «№ 45-⏎12/24»
    t = re.sub(r"(\d[-/.–—])[ \t]*\n[ \t]*(?=[\dA-Za-zА-Яа-я])", r"\1", t)
    # знак номера перед переносом: «№⏎123»
    t = re.sub(r"(№|N)[ \t]*\n[ \t]*(?=\d)", r"\1 ", t)
    # слово, перенесённое по слогам: «пись-⏎мо»
    t = re.sub(r"([а-яё" + KZ_LETTERS + r"])-[ \t]*\n[ \t]*([а-яё" + KZ_LETTERS + r"])", r"\1\2", t)
    t = t.replace("\t", " ")
    return t


def norm_dashes(s: str) -> str:
    return _DASH_RE.sub("-", s)


def norm_number(num: str) -> str:
    """Нормализованный номер: без пробелов, тире → дефис, двойники → латиница, верхний регистр."""
    if not num:
        return ""
    s = clean_spaces(num)
    s = norm_dashes(s)
    s = s.upper().translate(_HOMO)
    s = re.sub(r"\s+", "", s)
    s = s.replace("№", "")
    s = s.strip(".,;:-_")
    return s


def fuzzy_number(num: str) -> str:
    """Ключ для нечёткого сравнения: без разделителей, OCR-путаница сведена."""
    s = norm_number(num)
    s = re.sub(r"[-/\\._ ]", "", s)
    return s.translate(_OCR_FUZZY)


def numbers_equal(a: str, b: str) -> bool:
    return bool(a) and norm_number(a) == norm_number(b)


def numbers_fuzzy(a: str, b: str) -> int:
    """0 — совпадает точно; 1 — нечётко (OCR, разделители); 2 — не совпадает."""
    if not a or not b:
        return 2
    na, nb = norm_number(a), norm_number(b)
    if na == nb:
        return 0
    fa, fb = fuzzy_number(a), fuzzy_number(b)
    if not fa or not fb:
        return 2
    if fa == fb:
        return 1
    # одна-две ошибки OCR для длинных номеров
    from rapidfuzz.distance import Levenshtein
    d = Levenshtein.distance(fa, fb)
    longest = max(len(fa), len(fb))
    digits_a = re.sub(r"\D", "", fa)
    digits_b = re.sub(r"\D", "", fb)
    if longest >= 5 and d <= 1 and abs(len(digits_a) - len(digits_b)) <= 1:
        return 1
    if longest >= 9 and d <= 2:
        return 1
    return 2


def has_digit(s: str) -> bool:
    return any(ch.isdigit() for ch in s)


def strip_accents_lower(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    return s.lower().replace("ё", "е")


def norm_for_search(s: str) -> str:
    return strip_accents_lower(clean_spaces(norm_dashes(s)))


TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh",
    "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "ә": "a", "ғ": "g", "қ": "q", "ң": "n", "ө": "o", "ұ": "u", "ү": "u", "һ": "h", "і": "i",
    "№": "N",
}


def translit(s: str) -> str:
    out = []
    for ch in s:
        low = ch.lower()
        if low in TRANSLIT:
            t = TRANSLIT[low]
            out.append(t.capitalize() if ch != low and t else t)
        else:
            out.append(ch)
    return "".join(out)


def stem_regex(phrase: str) -> str:
    """Регулярное выражение для фразы во всех падежах: «Договор займа» → «Договор\\w{0,3}\\s+займ\\w{0,3}»."""
    words = re.findall(WORD + r"+|\d+|[№\-/]", phrase)
    parts = []
    for w in words:
        if re.fullmatch(WORD + r"+", w) and len(w) > 4:
            stem = w[:-2] if len(w) > 6 else w[:-1]
            parts.append(re.escape(stem) + WORD + r"{0,4}")
        elif re.fullmatch(WORD + r"+", w):
            parts.append(re.escape(w) + WORD + r"{0,3}")
        else:
            parts.append(re.escape(w))
    return r"\s*".join(parts) if len(parts) <= 1 else r"\s+".join(parts).replace(r"\s+\-\s+", r"\s*-\s*").replace(r"\s+№\s+", r"\s*№\s*")


# Конец предложения: точка/точка с запятой, не являющиеся точкой сокращения (г., ст., исх., вх., п., т.д.)
ABBR_LB = (r"(?<![А-ЯЁA-Z])(?<!\bг)(?<!\bгг)(?<!\bп)(?<!\bпп)(?<!\bст)(?<!\bч)(?<!\bт)(?<!\bд)(?<!исх)(?<!вх)"
           r"(?<!\bул)(?<!\bим)(?<!\bдр)(?<!\bпр)(?<!\bкв)(?<!\bтыс)(?<!\bмлн)(?<!\bруб)(?<!\bтг)(?<!\bшт)(?<!\bл)"
           r"(?<!\bэкз)(?<!\bрег)(?<!\bж)(?<!\bобл)(?<!\bр)(?<!\bmr)(?<!\bno)(?<!\bNo)(?<!\bN)(?<!\d)")
SENT_END_RE = re.compile(ABBR_LB + r"[.;!?](?=\s|$)")
