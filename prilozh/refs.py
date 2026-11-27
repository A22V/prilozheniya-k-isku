"""Поиск ссылок на документы в тексте (раздел 4.3 ТЗ): вид, номера, даты, перечисления, диапазоны,
входящие номера, сокращения «далее —», отсылки «(приложение № N)», связи между документами."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import doctypes
from .dates import DateMatch, find_dates
from .textnorm import ABBR_LB, KZ_LETTERS, has_digit, norm_dashes, norm_number

W = r"A-Za-zА-Яа-яЁё" + KZ_LETTERS
NUM_TOKEN = (r"(?P<num>[0-9" + W + r"][0-9" + W + r"]*"
             r"(?:(?:\s?[-\u2010-\u2015/\\]{1,2}\s?(?=[0-9" + W + r"]*\d)|[-\u2010-\u2015/\\.]{1,2}(?=[0-9" + W + r"]))[0-9" + W + r"]+)*)")
# Знак номера. «N» — только заглавная и только перед цифрой.
MARK = r"(?P<mark>№\s?№|№|(?<![" + W + r"])N(?:o|о|°)?\.?(?=\s?\d)|(?<![" + W + r"])No\.?|(?<![" + W + r"])[нН]омер(?:ом|а|у|е)?(?=\s+\S*\d)|(?<![" + W + r"])нөмір\w*)"
NUM_RE = re.compile(MARK + r"\s*" + NUM_TOKEN)
BARE_NUM_RE = re.compile(r"\s{0,2}" + NUM_TOKEN)
RANGE_RE = re.compile(r"^(\d{1,4})\s?[–—]\s?(\d{1,4})$")
RANGE_HYPHEN_RE = re.compile(r"^(\d{1,4})-(\d{1,4})$")
RANGE_PO_RE = re.compile(r"с\s+№\s*(\d{1,4})\s+по\s+№?\s*(\d{1,4})", re.IGNORECASE)
NPA_NUM_RE = re.compile(r"-(?:[IVXLCІ]+|[IVX]+\s*(?:ЗРК|ҚРЗ))$")
IBAN_RE = re.compile(r"^KZ\d{2}[A-Z0-9]{13,16}$", re.IGNORECASE)

SENT_BREAK_RE = re.compile(ABBR_LB + r"[.!?;](?=\s+[«\"(]?[А-ЯЁA-Z" + KZ_LETTERS.upper() + r"0-9])|\n")
FILLER_OK = re.compile(
    r"^[\s,()«»\"'.:–—\-]*(?:(?:от|г|гг|года|год|ж|жылғы|за|исх|вх|входящ\w*|исходящ\w*|рег|и|а\s+также|также|или|"
    r"№|N|No|dated|of|and)[\s,()«».:–—\-]*)*$",
    re.IGNORECASE)
NUM_STOP_AFTER = re.compile(r"^\s*(?:тенге|тг\.?|₸|%|процент|руб|долл|евро|USD|KZT|шт|л\.|лист|экз|дн|календар|месяц|лет|год[ау]?\b|г\.|час|минут|кв\.|м2|м²|км|кг|тонн)", re.IGNORECASE)
NUM_BEFORE_STOP = re.compile(r"(?:\bп\.|\bпп\.|\bпункт\w*|\bподпункт\w*|\bраздел\w*|\bстать\w*|\bст\.|\bглав\w*|\bчаст\w*|\bабзац\w*|\bтабл\w*|\bстр\.|\bл\.\s*д\.|\bдел[оау]\b)\s*$", re.IGNORECASE)
IN_MARK_RE = re.compile(r"(?:\bвх\.?|\bвходящ\w*|\bкіріс\w*|\bрег\.)[^№N\d]{0,12}$", re.IGNORECASE)
OUT_MARK_RE = re.compile(r"(?:\bисх\.?|\bисходящ\w*|\bшығ\w*\.?)[^№N\d]{0,12}$", re.IGNORECASE)
REPLY_MARK_RE = re.compile(r"(?:\bна\s+(?:ваш|ваше|исх\.?)?\s*|\bв\s+ответ\s+на\s+(?:ваш\s+)?)$", re.IGNORECASE)
APP_REF_RE = re.compile(
    r"\(\s*(?:см\.\s*)?(?:приложени[еяй]|прил\.)\s*(?:№\s*)?(?P<nums>\d{1,3}(?:\s*(?:[-–—,]|и)\s*\d{1,3})*)(?:\s+к\s+[^)]{0,40})?\s*\)",
    re.IGNORECASE)
ALIAS_RE = re.compile(
    r"^\s*[,;]?\s*\(\s*(?:далее(?:\s+по\s+тексту)?|бұдан\s+әрі|hereinafter)\s*[-–—:]?\s*(?:[-–—]\s*)?[«\"“]?(?P<alias>[^)»\"”]{2,60}?)[»\"”]?\s*\)")
ABSENT_AFTER_RE = re.compile(
    r"^[^.;]{0,60}?\b(?:не\s+(?:был[аио]?\s+)?(?:представлен|предоставлен|составлен|подписан|направлен|получен|выдан|оформлен|заключ)\w*|"
    r"отсутству\w*|не\s+имеется|не\s+существует)",
    re.IGNORECASE)
ABSENT_BEFORE_RE = re.compile(
    r"(?:\bотсутству\w*|\bне\s+(?:представил\w*|предоставил\w*|составил\w*|подписал\w*|направил\w*|выдал\w*|получил\w*)|\bбез)\s+(?:\w+\s+){0,2}$",
    re.IGNORECASE)
REL_PART_RE = re.compile(r"^\s*,?\s*(?:к|являющ\w+\s+неотъемлемой\s+частью|заключенн\w+\s+к)\s*$", re.IGNORECASE)
REL_REPLY_RE = re.compile(r"^\s*,?\s*(?:на|в\s+ответ\s+на|в\s+ответ\s+на\s+(?:ваш|ваше))\s*$", re.IGNORECASE)
REL_EXEC_RE = re.compile(r"^\s*,?\s*(?:во\s+исполнение|по|согласно|в\s+соответствии\s+с|в\s+рамках|на\s+основании)\s*$", re.IGNORECASE)
REL_OBJ_RE = re.compile(r"^\s*,?\s*(?:возражени\w+\s+на|в\s+связи\s+с)\s*$", re.IGNORECASE)

NPA_CONTEXT_RE = re.compile(
    r"Республики\s+Казахстан|\bРК\b|Правительств\w*|нормативн\w*|\bНП\s*ВС\b|Министр\w*|Верховн\w+\s+Суд\w*\s+Республики|"
    r"Кодекс\w*|Закон\w*|утвержд[её]н\w*\s+(?:приказом|постановлением)|зарегистрирован\w*\s+в\s+Реестре\s+государственной\s+регистрации\s+нормативных",
    re.IGNORECASE)
NPA_TYPES = {"prikaz", "postanovlenie", "reshenie", "sud_akt", "postanovlenie_akimata", "pismo", "razreshenie"}
NPA_STRONG_RE = re.compile(r"нормативн\w*\s+постановлени\w*|Правительства\s+Республики|приказ\w*\s+(?:и\.\s*о\.\s*)?Министр\w*|\bНП\s*ВС\b|Реестре\s+государственной\s+регистрации\s+нормативных", re.IGNORECASE)


@dataclass
class NumTok:
    start: int
    end: int
    raw: str
    kind: str = "own"       # own | in | reply | alt
    marker: str = ""
    is_range: bool = False
    range_vals: list[str] = field(default_factory=list)


@dataclass
class Ref:
    """Одна ссылка на документ в тексте (ещё не сведённая в реестр)."""
    type_id: str
    type_text: str
    start: int
    end: int
    numbers: list[dict] = field(default_factory=list)   # {"num", "kind"}
    date: str = ""               # ISO
    date_raw: str = ""
    date_valid: bool = True
    in_date: str = ""
    author: str = ""
    addressee: str = ""
    from_range: bool = False
    absent: bool = False
    npa: bool = False
    npa_reason: str = ""
    app_refs: list[int] = field(default_factory=list)
    alias: str = ""
    relations: list[tuple[str, int]] = field(default_factory=list)   # (вид связи, индекс ссылки в списке)
    qualifier: str = ""          # слова после вида («займа», «осмотра»)
    party_hint: str = ""
    kk: bool = False

    @property
    def main_number(self) -> str:
        for n in self.numbers:
            if n["kind"] in ("own", "alt"):
                return n["num"]
        return ""

    @property
    def has_requisites(self) -> bool:
        return bool(self.numbers or self.date)


def _clean_num(raw: str) -> str:
    s = raw.strip().rstrip(".,;:")
    s = re.sub(r"\s*([-/\\])\s*", r"\1", s)
    return s


def _find_numbers(text: str, dates: list[DateMatch]) -> list[NumTok]:
    out: list[NumTok] = []
    date_spans = [(d.start, d.end) for d in dates]
    app_spans = [(m.start(), m.end()) for m in APP_REF_RE.finditer(text)]

    def overlaps_date(s, e):
        return any(s < de and ds < e for ds, de in date_spans)

    for m in NUM_RE.finditer(text):
        raw = m.group("num")
        s, e = m.start(), m.end()
        if any(a <= s < b for a, b in app_spans):
            continue  # «(приложение № 17 к иску)» — номер пункта перечня, а не документа
        # номер не может начинаться внутри даты
        if overlaps_date(m.start("num"), m.end("num")):
            # «№ 12.05.2025» — редко; но «№ 5 от 12.05.2025» сюда не попадает
            continue
        raw_c = _clean_num(raw)
        # «№ 123 от» — токен не должен поглощать слово «от»
        if not has_digit(raw_c):
            continue
        if re.fullmatch(r"\d{1,3}(?:\s\d{3})+", raw.strip()):
            continue  # сумма «1 234 567»
        before = text[max(0, s - 25):s]
        tok = NumTok(s, s + len(m.group(0).rstrip(".,;: ")), raw_c, marker=m.group("mark"))
        if IN_MARK_RE.search(before):
            tok.kind = "in"
        elif REPLY_MARK_RE.search(before):
            tok.kind = "reply"
        if NPA_NUM_RE.search(raw_c):
            tok.kind = "npa"
        if IBAN_RE.match(raw_c):
            continue
        rr = RANGE_RE.match(norm_dashes(raw_c) if False else raw_c)
        if rr or (tok.marker.replace(" ", "") == "№№" and RANGE_HYPHEN_RE.match(raw_c)):
            mm = rr or RANGE_HYPHEN_RE.match(raw_c)
            a, b = int(mm.group(1)), int(mm.group(2))
            if 0 < b - a <= 50:
                tok.is_range = True
                tok.range_vals = [str(i) for i in range(a, b + 1)]
        out.append(tok)
    # «с № 1 по № 5»
    for m in RANGE_PO_RE.finditer(text):
        a, b = int(m.group(1)), int(m.group(2))
        if 0 < b - a <= 50:
            out = [t for t in out if not (m.start() <= t.start < m.end())]
            out.append(NumTok(m.start(), m.end(), f"{a}-{b}", is_range=True, range_vals=[str(i) for i in range(a, b + 1)], marker="№"))
    out.sort(key=lambda t: t.start)
    return out


PLURAL_RE = re.compile(r"(?:ые|ия|ии|ы|и|ов|ей|ий|ам|ами|ах)$|\bДС$", re.IGNORECASE)


def _bare_numbers_after(text: str, pos: int, limit: int) -> list[NumTok]:
    """Номера без знака «№» в перечислении после «№№ 701, 708 и 744»."""
    out = []
    p = pos
    while p < limit:
        m = re.match(r"\s*(?:,|и|;)\s*(?P<num>\d[\w/-]*)", text[p:limit])
        if not m:
            break
        raw = m.group("num")
        nxt = text[p + m.end():p + m.end() + 12]
        if NUM_STOP_AFTER.match(nxt) or re.match(r"\s\d{3}\b", nxt) or re.match(r"[.]\d", nxt):
            break
        out.append(NumTok(p + m.start("num"), p + m.end(), _clean_num(raw), marker="№"))
        p = p + m.end()
    return out


def _sentence_bounds(text: str) -> list[int]:
    return [m.start() for m in SENT_BREAK_RE.finditer(text)]


MARKERLESS_TYPES = {"platezhka", "schet_faktura", "kvitanciya", "nakladnaya", "schet", "gosposhlina", "ks"}


def extract(text: str) -> list[Ref]:
    """Найти ссылки на документы в одном фрагменте (абзаце) подготовленного текста."""
    tms = doctypes.find_types(text)
    if not tms:
        return []
    dates = find_dates(text)
    nums = _find_numbers(text, dates)
    breaks = _sentence_bounds(text)

    events: list[tuple[int, int, str, object]] = []
    for tm in tms:
        events.append((tm.start, tm.end, "T", tm))
    for nt in nums:
        events.append((nt.start, nt.end, "N", nt))
        prev_t = [tm for tm in tms if tm.end <= nt.start and nt.start - tm.end < 60]
        plural = bool(prev_t) and bool(PLURAL_RE.search(prev_t[-1].text))
        if nt.marker.replace(" ", "") == "№№" or (plural and nt.kind == "own"):
            for bt in _bare_numbers_after(text, nt.end, min(len(text), nt.end + 300)):
                events.append((bt.start, bt.end, "N", bt))
    for d in dates:
        events.append((d.start, d.end, "D", d))
    for b in breaks:
        events.append((b, b + 1, "B", None))
    events.sort(key=lambda e: (e[0], {"B": 0, "T": 1, "N": 2, "D": 3}[e[2]]))

    refs: list[Ref] = []
    cur_type = None       # TypeMatch
    cur: Ref | None = None
    last_end = 0          # конец последнего элемента текущей ссылки
    pending_kk: list[tuple] = []  # реквизиты до казахского вида
    consumed_nums: set[int] = set()

    def new_ref(tm) -> Ref:
        r = Ref(tm.type.id, tm.text, tm.start, tm.end, kk=tm.kk)
        refs.append(r)
        return r

    def gap_ok(a: int, b: int, words_allowed: int) -> bool:
        gap = text[a:b].replace("...", " ").replace("…", " ").replace("\ue000", "").replace("\ue001", "")
        gap = APP_REF_RE.sub(" ", gap)
        if FILLER_OK.match(gap):
            return True
        words = re.findall(r"[" + W + r"0-9]+", gap)
        return len(words) <= words_allowed and not re.search(r"[.;!?](?:\s|$)", gap.replace("исх.", "").replace("вх.", "").replace(" г.", ""))

    i = 0
    while i < len(events):
        s, e, kind, obj = events[i]
        if kind == "B":
            cur_type, cur = None, None
            pending_kk.clear()
        elif kind == "T":
            tm = obj
            # казахский порядок: «2025 жылғы 1 қазандағы № 123 хат»
            if tm.kk and pending_kk:
                r = new_ref(tm)
                for pk in pending_kk:
                    _apply_req(r, pk)
                r.start = min(r.start, pending_kk[0][0])
                pending_kk.clear()
                cur_type, cur, last_end = None, None, tm.end
            elif (tm.text.lower().startswith(("исх", "шығ")) and cur_type is not None and cur is None
                  and gap_ok(last_end, tm.start, 3)):
                # «претензия исх. № 701» — «исх.» уточняет уже названный вид
                last_end = tm.end
            else:
                cur_type, cur, last_end = tm, None, tm.end
                # номер без знака сразу после вида: «п/п 1267», «платежным поручением 1267»
                if tm.type.id in MARKERLESS_TYPES:
                    m = re.match(r"\s{1,2}(?P<num>\d[\d/-]{1,15})(?![\d.])", text[tm.end:tm.end + 20])
                    if m and not NUM_STOP_AFTER.match(text[tm.end + m.end():tm.end + m.end() + 12]):
                        if not any(d.start <= tm.end + m.start("num") < d.end for d in dates):
                            events.insert(i + 1, (tm.end + m.start("num"), tm.end + m.end(), "N",
                                                  NumTok(tm.end + m.start("num"), tm.end + m.end(), m.group("num"), marker="")))
        elif kind == "N":
            nt: NumTok = obj
            if id(nt) in consumed_nums:
                i += 1
                continue
            before = text[max(0, s - 30):s]
            if NUM_BEFORE_STOP.search(before):
                i += 1
                continue
            if nt.kind == "npa":
                if cur is not None:
                    cur.npa = True
                    cur.npa_reason = f"номер нормативного акта «{nt.raw}»"
                i += 1
                continue
            if cur_type is None:
                pending_kk.append((s, e, "N", nt))
                i += 1
                continue
            # альтернативный номер «№ 312 (№ 10/2)»
            if cur is not None and nt.kind == "own" and re.fullmatch(r"\s*\(\s*", text[last_end:s]) and cur.numbers and not cur.date:
                cur.numbers.append({"num": nt.raw, "kind": "alt"})
                last_end = e
                # закрывающая скобка
                mclose = re.match(r"\s*\)", text[e:])
                if mclose:
                    last_end = e + mclose.end()
                i += 1
                continue
            if nt.kind == "in" and cur is not None:
                cur.numbers.append({"num": nt.raw, "kind": "in"})
                last_end = e
                cur.end = e
                # дата входящего номера
                if i + 1 < len(events) and events[i + 1][2] == "D" and re.fullmatch(r"\s*(?:от\s*)?", text[e:events[i + 1][0]], re.I):
                    cur.in_date = events[i + 1][3].iso
                    last_end = events[i + 1][1]
                    i += 1
                    mclose = re.match(r"\s*\)", text[last_end:])
                    if mclose:
                        last_end += mclose.end()
                    cur.end = last_end
                i += 1
                continue
            if nt.kind == "reply":
                # «на № 123 от …» — ссылка на другой документ (письмо), связанный с текущим
                r = Ref("pismo", "на №", s, e)
                r.numbers.append({"num": nt.raw, "kind": "own"})
                if i + 1 < len(events) and events[i + 1][2] == "D" and re.fullmatch(r"\s*(?:от\s*)?", text[e:events[i + 1][0]], re.I):
                    d = events[i + 1][3]
                    r.date, r.date_raw, r.date_valid = d.iso, d.raw, d.valid
                    r.end = events[i + 1][1]
                    i += 1
                refs.append(r)
                if cur is not None:
                    cur.relations.append(("reply_to", len(refs) - 1))
                i += 1
                continue
            # «письмом от 01.10.2025 № 123» — номер после даты
            if cur is not None and cur.date and not cur.numbers and gap_ok(last_end, s, 1):
                cur.numbers.append({"num": nt.raw, "kind": "range" if nt.is_range else "own"})
                cur.end = e
                last_end = e
                i += 1
                continue
            # обычный номер: начинает новый документ того же вида или дополняет текущий
            allowed = 9 if cur is None else 2
            anchor = last_end
            if not gap_ok(anchor, s, allowed):
                cur_type, cur = None, None
                pending_kk.append((s, e, "N", nt))
                i += 1
                continue
            if cur is None or cur.numbers or cur.date:
                cur = new_ref(cur_type)
                cur.qualifier = _qualifier(text[cur_type.end:s])
                if refs and len(refs) > 1:
                    prev_same = [r for r in refs[:-1] if r.type_id == cur.type_id and r.start == cur.start]
                    if prev_same:
                        cur.qualifier = prev_same[-1].qualifier
                        cur.author = prev_same[-1].author
                        cur.start = s
            if nt.is_range:
                cur.numbers.append({"num": nt.raw, "kind": "range"})
                cur.from_range = True
            else:
                cur.numbers.append({"num": nt.raw, "kind": "own"})
            cur.end = e
            last_end = e
        elif kind == "D":
            d: DateMatch = obj
            if cur_type is None:
                pending_kk.append((s, e, "D", d))
                i += 1
                continue
            if cur is not None and cur.numbers and not cur.date:
                if gap_ok(last_end, s, 1) and re.search(r"(?:^|\s)(?:от|dated|of|г\.)?\s*[«\"]?$", text[last_end:s], re.I):
                    cur.date, cur.date_raw, cur.date_valid = d.iso, d.raw, d.valid
                    cur.end = e
                    last_end = e
                    i += 1
                    continue
            if cur is None or cur.date:
                # «актом осмотра от 19.11.2025» — дата без номера
                gap = text[last_end:s]
                if re.search(r"(?:^|\s)от\s*$", gap, re.I) and gap_ok(last_end, s, 6):
                    cur = new_ref(cur_type)
                    cur.qualifier = _qualifier(text[cur_type.end:s])
                    cur.date, cur.date_raw, cur.date_valid = d.iso, d.raw, d.valid
                    cur.end = e
                    last_end = e
        i += 1

    # отфильтровать номера-диапазоны → развернуть
    expanded: list[Ref] = []
    index_map: dict[int, int] = {}
    for idx, r in enumerate(refs):
        rng = [n for n in r.numbers if n["kind"] == "range"]
        if rng:
            vals = []
            mrange = RANGE_RE.match(rng[0]["num"]) or RANGE_HYPHEN_RE.match(rng[0]["num"])
            a, b = int(mrange.group(1)), int(mrange.group(2))
            vals = [str(x) for x in range(a, b + 1)]
            for j, v in enumerate(vals):
                rr = Ref(r.type_id, r.type_text, r.start, r.end, [{"num": v, "kind": "own"}], r.date, r.date_raw,
                         r.date_valid, from_range=True, qualifier=r.qualifier, kk=r.kk)
                if j == 0:
                    index_map[idx] = len(expanded)
                expanded.append(rr)
        else:
            index_map[idx] = len(expanded)
            expanded.append(r)
    for r in expanded:
        r.relations = [(k, index_map.get(t, t)) for k, t in r.relations]
    refs = expanded

    # «№ 101, 102, 103 от 05.05.2025» — общая дата перечисления
    for k in range(len(refs) - 1, 0, -1):
        r = refs[k]
        if r.date:
            j = k - 1
            while j >= 0 and refs[j].type_id == r.type_id and not refs[j].date and refs[j].numbers \
                    and re.fullmatch(r"[\s,и№N]*", text[refs[j].end:refs[j + 1].start] if refs[j].end <= refs[j + 1].start else ""):
                refs[j].date, refs[j].date_raw, refs[j].date_valid = r.date, r.date_raw, r.date_valid
                j -= 1
    _post_process(text, refs)
    return refs


def _apply_req(r: Ref, pk) -> None:
    s, e, kind, obj = pk
    if kind == "N":
        r.numbers.append({"num": obj.raw, "kind": "own" if obj.kind != "in" else "in"})
    elif kind == "D" and not r.date:
        r.date, r.date_raw, r.date_valid = obj.iso, obj.raw, obj.valid


def _qualifier(gap: str) -> str:
    words = re.findall(r"[" + W + r"]+", gap)
    stop = {"от", "г", "исх", "вх", "за", "и", "№", "N", "года"}
    words = [w for w in words if w.lower() not in stop]
    return " ".join(words[:5])


def _post_process(text: str, refs: list[Ref]) -> None:
    for i, r in enumerate(refs):
        after = text[r.end:r.end + 160]
        before = text[max(0, r.start - 60):r.start]
        window = text[max(0, r.start - 120):r.end + 120]
        # сокращение «(далее — Договор займа)»
        m = ALIAS_RE.match(after)
        if m and not r.alias:
            r.alias = m.group("alias").strip()
        # отсутствующий документ
        if ABSENT_AFTER_RE.match(after) or ABSENT_BEFORE_RE.search(before):
            nxt = refs[i + 1].start - r.end if i + 1 < len(refs) else 9999
            m2 = ABSENT_AFTER_RE.match(after)
            if (m2 and m2.end() < nxt) or ABSENT_BEFORE_RE.search(before):
                r.absent = True
        # «(приложение № 17 к иску)»
        ma = APP_REF_RE.search(after[:140])
        if ma:
            nxt_start = refs[i + 1].start if i + 1 < len(refs) else len(text)
            if r.end + ma.start() < nxt_start + 2:
                nums = re.findall(r"\d{1,3}", ma.group("nums"))
                if re.search(r"\d\s*[-–—]\s*\d", ma.group("nums")) and len(nums) == 2:
                    a, b = int(nums[0]), int(nums[1])
                    r.app_refs = list(range(a, b + 1)) if 0 < b - a <= 50 else [a, b]
                else:
                    r.app_refs = [int(x) for x in nums]
        # нормативные акты
        if r.type_id in NPA_TYPES:
            ctx = text[r.start:min(len(text), r.end + 90)]
            if NPA_STRONG_RE.search(text[max(0, r.start - 40):r.end + 90]) or (
                    r.type_id in ("prikaz", "postanovlenie") and NPA_CONTEXT_RE.search(ctx)):
                r.npa = True
                r.npa_reason = r.npa_reason or "нормативный правовой акт"
        if any(NPA_NUM_RE.search(n["num"]) for n in r.numbers):
            r.npa = True
            r.npa_reason = r.npa_reason or "номер нормативного акта"
        _ = window
    # «№ 101, 102, 103 от … (приложение № 7)» — отсылка относится ко всему перечислению
    for k in range(len(refs) - 1, 0, -1):
        if refs[k].app_refs:
            j = k - 1
            while j >= 0 and refs[j].type_id == refs[k].type_id and not refs[j].app_refs and \
                    re.fullmatch(r"[\s,и№N]*", text[refs[j].end:refs[j + 1].start] if refs[j].end <= refs[j + 1].start else "x"):
                refs[j].app_refs = list(refs[k].app_refs)
                j -= 1
    # связи между соседними ссылками
    for i in range(len(refs) - 1):
        a, b = refs[i], refs[i + 1]
        gap = text[a.end:b.start]
        # пропустить «(далее — …)» и «(приложение № …)» в промежутке
        gap2 = re.sub(r"\([^)]*\)", " ", gap)
        gap2 = re.sub(r"^\s*(?:г\.|года)\s*", "", gap2)
        if REL_PART_RE.match(gap2):
            a.relations.append(("part_of", i + 1))
        elif REL_REPLY_RE.match(gap2) or re.match(r"^\s*,?\s*(?:ответ\w*\s+на|возражени\w*\s+на)\s*$", gap2, re.I):
            a.relations.append(("reply_to", i + 1))
        elif REL_EXEC_RE.match(gap2):
            a.relations.append(("under", i + 1))
        elif REL_OBJ_RE.match(gap2):
            a.relations.append(("objection_to", i + 1))


def number_keys(r: Ref) -> list[str]:
    return [norm_number(n["num"]) for n in r.numbers if n["kind"] in ("own", "alt", "in")]
