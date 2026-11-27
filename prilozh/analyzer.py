"""Модуль А: анализ основного документа — реестр документов, перечень приложений, проверки, хронология."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from . import doctypes
from .dates import find_dates, iso_to_ru
from .docreader import DocText, Para
from .parties import PartyMatcher, author_addressee, parties_from_header
from .refs import Ref, extract
from .textnorm import SENT_END_RE, KZ_LETTERS, norm_number, prepare_text, stem_regex

LIST_HEAD_RE = re.compile(
    r"^\s*(?:Приложени[ея]|Перечень\s+(?:прилагаемых\s+)?(?:документов|приложений)|Прилагаемые\s+документы|"
    r"Прилагаемы[ей]\s+к\s+\w+\s+документы|Қосымша(?:лар)?|Қоса\s+берілетін\s+құжаттар|Attachments|Enclosures)\b\s*[:.\-–—]?\s*(?P<rest>.*)$",
    re.IGNORECASE)
LIST_STOP_RE = re.compile(
    r"^\s*(?:С\s+уважением|Представител\w*|Генеральн\w+\s+директор|Директор|Руководител\w*|Председател\w*|Подпись|"
    r"М\.\s?П\.|«\s*_+\s*»|_{3,}|Дата\s*[:«_]|Исполнитель\s*:|Исп\.|Тел\.|Истец\s*[:/_]|Ответчик\s*[:/_]|"
    r"Заявитель\s*[:/_]|Адвокат|Юрист|Начальник|По\s+доверенности|Құрметпен)", re.IGNORECASE)
ITEM_NUM_RE = re.compile(r"^\s*(?P<n>\d{1,3})\s*[.)]\s*(?:\)\s*)?")
SHEETS_RE = re.compile(r"(?:на|в)\s+(\d{1,4})\s*(?:л(?:\.|ист\w*)|стр\w*\.?)(?!\w)", re.IGNORECASE)
COUNT_RE = re.compile(r"\(?\s*(?:всего\s+|в\s+количестве\s+)?(\d{1,4})\s*(?:шт\.?|штук\w*|ед\.|экз\.?(?!\s*(?:для|на))|документ\w*|фото\w*|фотографи\w*|снимк\w*|файл\w*)\s*\)?", re.IGNORECASE)
COPY_PREFIX_RE = re.compile(r"^\s*(?:нотариально\s+(?:заверенн\w+\s+|удостоверенн\w+\s+)?)?(?:копи[яи]|оригинал\w*|заверенн\w+\s+копи[яи]|электронн\w+\s+копи[яи]|скан[-\s]?копи[яи]|выписк\w+\s+из)\s+", re.IGNORECASE)


@dataclass
class Analysis:
    paras: list[dict] = field(default_factory=list)       # абзацы для показа
    registry: list[dict] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)       # пункты перечня из документа
    list_found: bool = False
    list_para_range: tuple[int, int] = (-1, -1)
    struck: list[dict] = field(default_factory=list)      # ссылки из зачёркнутого текста
    excluded: list[dict] = field(default_factory=list)    # НПА и прочее исключённое
    checks: list[dict] = field(default_factory=list)      # предупреждения 4.7
    parties: list[dict] = field(default_factory=list)
    main_date: str = ""
    doc_warnings: list[dict] = field(default_factory=list)
    aliases: dict = field(default_factory=dict)


def _snippet(text: str, s: int, e: int, radius: int = 150) -> str:
    a = max(0, s - radius)
    b = min(len(text), e + radius)
    return ("…" if a > 0 else "") + text[a:b].replace("\n", " ") + ("…" if b < len(text) else "")


def _sentence(text: str, s: int, e: int) -> str:
    ends = [m.end() for m in SENT_END_RE.finditer(text, 0, s)]
    a = max([0] + ends + [text.rfind("\n", 0, s) + 1])
    m = SENT_END_RE.search(text[e:])
    b = e + m.end() if m else len(text)
    return text[a:b].strip()[:400]


def find_list_section(paras: list[Para]) -> tuple[int, int, str]:
    """Индекс абзаца-заголовка «Приложения», конец раздела и текст в строке заголовка."""
    for i in range(len(paras) - 1, -1, -1):
        p = paras[i]
        txt = p.full.strip()
        m = LIST_HEAD_RE.match(txt)
        if not m or p.footnote:
            continue
        rest = m.group("rest").strip()
        # «Приложение № 2 к Договору …» в тексте — не заголовок перечня
        if re.match(r"^№?\s*\d+\s+к\s+", rest) or (rest and not re.match(r"^(?:\d{1,3}[.)]|[:—–-]|копи|1\s)", rest, re.I) and len(rest) > 0 and not rest[0].isdigit() and len(txt) > 60):
            continue
        if i < len(paras) * 0.3 and len(paras) > 20:
            continue
        end = i + 1
        while end < len(paras):
            t = paras[end].full.strip()
            if LIST_STOP_RE.match(t) or paras[end].footnote:
                break
            dm = find_dates(t)
            if dm and len(t) < 40 and dm[0].start < 5:
                break
            end += 1
        return i, end, rest
    return -1, -1, ""


def parse_list_items(paras: list[Para], start: int, end: int, head_rest: str) -> list[dict]:
    lines: list[tuple[str, str]] = []   # (номер или "", текст)
    if head_rest:
        parts = re.split(r"(?:^|(?<=[;.\s]))(\d{1,3})\s*[.)]\s+", " " + head_rest)
        if len(parts) > 2:
            for k in range(1, len(parts), 2):
                lines.append((parts[k], parts[k + 1].strip(" ;")))
        else:
            lines.append(("", head_rest))
    for p in paras[start + 1:end]:
        label = p.num_label.strip()
        txt = p.text.strip()
        m = re.match(r"^(\d{1,3})[.)]?$", label) if label else None
        if m:
            lines.append((m.group(1), txt))
            continue
        m2 = ITEM_NUM_RE.match(txt)
        if m2:
            # несколько пунктов в одном абзаце: «1. … 2. …»
            sub = re.split(r"(?:(?<=[;.])\s+)(\d{1,3})\s*[.)]\s+", txt[m2.end():])
            lines.append((m2.group("n"), sub[0].strip()))
            for k in range(1, len(sub), 2):
                lines.append((sub[k], sub[k + 1].strip()))
            continue
        if label and re.match(r"^[a-zа-я]\)?$", label, re.I):
            lines.append(("", txt))
            continue
        lines.append(("", txt))
    has_numbers = any(n for n, _ in lines)
    items: list[dict] = []
    seq = 0
    for n, t in lines:
        t = t.strip()
        if not t:
            continue
        if has_numbers and not n and items:
            items[-1]["text"] += " " + t       # перенос пункта на несколько строк
            continue
        seq += 1
        items.append({"number": n or str(seq), "text": t, "auto_number": not n})
    for it in items:
        it["text"] = re.sub(r"\s+", " ", it["text"]).strip(" ;")
        ms = SHEETS_RE.search(it["text"])
        it["sheets"] = int(ms.group(1)) if ms else None
        mc = COUNT_RE.search(it["text"])
        it["count"] = int(mc.group(1)) if mc else None
    return items


class _Merger:
    """Сведение упоминаний в реестр уникальных документов (раздел 4.6)."""

    def __init__(self):
        self.docs: list[dict] = []

    @staticmethod
    def _year(iso: str) -> str:
        return iso[:4] if iso else ""

    def _compatible(self, d: dict, r: Ref, author: str) -> tuple[bool, bool]:
        """(можно слить, сомнительно)"""
        if d["author"] and author and d["author"] != author:
            return False, False
        if d["date"] and r.date:
            if self._year(d["date"]) != self._year(r.date):
                return False, False
            if d["date"] != r.date:
                return True, True   # одна дата — опечатка? (покажем как конфликт)
        return True, False

    def add(self, r: Ref, author: str, addressee: str, mention: dict, source: str) -> dict:
        nums = [norm_number(n["num"]) for n in r.numbers if n["kind"] in ("own", "alt")]
        in_nums = [norm_number(n["num"]) for n in r.numbers if n["kind"] == "in"]
        best = None
        doubt = False
        for d in self.docs:
            dnums = set(d["_keys"])
            hit_num = bool(set(nums) & dnums) or bool(set(in_nums) & set(d["_in_keys"]))
            if nums and hit_num:
                same_type = d["type_id"] == r.type_id or {d["type_id"], r.type_id} <= {"pismo", "otvet", "uvedomlenie", "trebovanie", "pretenziya", "napominanie", "garant_pismo"}
                same_date = bool(d["date"] and r.date and d["date"] == r.date)
                if not (same_type or same_date):
                    continue
                ok, dbt = self._compatible(d, r, author)
                if not ok:
                    continue
                if not same_type:
                    dbt = True
                best, doubt = d, dbt
                break
            if not nums and not d["_keys"] and r.date and d["date"] == r.date and d["type_id"] == r.type_id:
                ok, dbt = self._compatible(d, r, author)
                if ok:
                    best, doubt = d, dbt or (bool(r.qualifier) and bool(d["qualifier"]) and r.qualifier.split()[0].lower()[:5] != d["qualifier"].split()[0].lower()[:5])
                    break
        if best is None and not nums and r.date:
            # «актом осмотра от 19.11.2025» при известном «акте № 5 от 19.11.2025»
            cands = [d for d in self.docs if d["type_id"] == r.type_id and d["date"] == r.date and d["_keys"]]
            if len(cands) == 1:
                best, doubt = cands[0], True
        if best is None and nums and not r.date:
            pass
        if best is None:
            d = {
                "id": f"D{len(self.docs) + 1:03d}", "type_id": r.type_id, "type_name": doctypes.by_id(r.type_id).name,
                "qualifier": r.qualifier, "numbers": [], "date": r.date, "date_raw": r.date_raw,
                "date_valid": r.date_valid, "dates_seen": [], "numbers_seen": [], "in_date": r.in_date,
                "author": author, "addressee": addressee, "relations": [], "mentions": [], "list_items": [],
                "app_refs": [], "source": source, "status": "proposed", "flags": {}, "summary": "",
                "summary_manual": False, "files": [], "alias": r.alias, "_keys": [], "_in_keys": [],
            }
            self.docs.append(d)
            best = d
        d = best
        if doubt:
            d["flags"]["merge_doubt"] = True
        for n in r.numbers:
            key = norm_number(n["num"])
            if n["kind"] in ("own", "alt") and key not in d["_keys"]:
                d["_keys"].append(key)
                d["numbers"].append({"num": n["num"], "kind": n["kind"]})
            elif n["kind"] == "in" and key not in d["_in_keys"]:
                d["_in_keys"].append(key)
                d["numbers"].append({"num": n["num"], "kind": "in"})
        if r.date:
            if not d["date"]:
                d["date"], d["date_raw"], d["date_valid"] = r.date, r.date_raw, r.date_valid
            if r.date not in d["dates_seen"]:
                d["dates_seen"].append(r.date)
        if not r.date_valid and r.date_raw:
            d["date_valid"] = False
            d["date_raw"] = r.date_raw
        if r.in_date and not d["in_date"]:
            d["in_date"] = r.in_date
        if author and not d["author"]:
            d["author"] = author
        if addressee and not d["addressee"]:
            d["addressee"] = addressee
        if r.qualifier and not d["qualifier"]:
            d["qualifier"] = r.qualifier
        if r.alias and not d["alias"]:
            d["alias"] = r.alias
        if r.from_range:
            d["flags"]["from_range"] = True
        if r.absent:
            d["flags"]["absent_mention"] = True
        for a in r.app_refs:
            if a not in d["app_refs"]:
                d["app_refs"].append(a)
        if mention:
            d["mentions"].append(mention)
        if source == "text" and d["source"] == "list":
            d["source"] = "text"
        return d


def analyze(doc: DocText, parties: list[dict] | None = None, doc_kind: str = "иск") -> Analysis:
    an = Analysis()
    paras = doc.paras
    an.doc_warnings = list(doc.warnings)
    # стороны
    header_parties = parties_from_header([p.full for p in paras])
    if parties:
        an.parties = parties
    else:
        an.parties = header_parties
    # раздел «Приложения»
    li, le, head_rest = find_list_section(paras)
    an.list_found = li >= 0
    an.list_para_range = (li, le)
    # алиасы сторон: «ТОО «Альфа» (далее — Общество)»
    for p in paras[:max(60, len(paras))]:
        for m in re.finditer(r"(?P<org>(?:ТОО|АО|ИП|ГУ|РГП|ГКП|КГП|ЖШС|АҚ)\s*[«\"][^»\"]{2,80}[»\"])[^()]{0,60}?\(\s*далее(?:\s+по\s+тексту)?\s*[-–—:]?\s*[«\"]?(?P<al>[^)»\"]{2,40})[»\"]?\s*\)", p.text):
            org, al = m.group("org"), m.group("al").strip()
            for party in an.parties:
                core = re.search(r"[«\"]([^»\"]+)[»\"]", org).group(1)
                if core and (core in party.get("name", "") or core in party.get("synonyms", [])):
                    if al not in party["synonyms"]:
                        party["synonyms"].append(al)
                    break
    pm = PartyMatcher(an.parties)
    merger = _Merger()

    prepared: list[str] = []
    for p in paras:
        prepared.append(prepare_text(p.full if p.num_label and not p.footnote else p.text))
        an.paras.append({"idx": p.idx, "text": p.full, "section": p.section, "heading": p.heading,
                         "struck": p.struck, "in_table": p.in_table, "footnote": p.footnote})

    alias_defs: list[tuple[str, dict]] = []
    ref_doc: list[tuple[Ref, dict, int]] = []
    for pi, p in enumerate(paras):
        if an.list_found and li <= pi < le:
            continue
        text = prepared[pi]
        refs = extract(text)
        for r in refs:
            mention = {"para": pi, "start": r.start, "end": r.end, "section": p.section,
                       "snippet": _snippet(text, r.start, r.end), "sentence": _sentence(text, r.start, r.end),
                       "text": text[r.start:r.end]}
            if r.npa:
                an.excluded.append({"reason": r.npa_reason or "нормативный акт", "type": doctypes.by_id(r.type_id).name,
                                    "numbers": [n["num"] for n in r.numbers], "date": r.date, **mention})
                continue
            if not r.has_requisites:
                continue
            te = r.start + len(r.type_text)
            author, addressee = author_addressee(text, r.start, te, r.end, pm)
            if r.type_id == "soglasie_prokurora" and not author:
                author = "Прокурор"
            d = merger.add(r, author, addressee, mention, "text")
            ref_doc.append((r, d, pi))
            if r.alias:
                alias_defs.append((r.alias, d))
        # связи (индексы внутри абзаца → документы)
        local = [(r, d) for (r, d, ppi) in ref_doc if ppi == pi]
        for idx, (r, d) in enumerate(local):
            for kind, tgt in r.relations:
                if 0 <= tgt < len(refs):
                    tr = refs[tgt]
                    td = next((dd for rr, dd in local if rr is tr), None)
                    if td is not None and td is not d and not any(x["doc"] == td["id"] and x["kind"] == kind for x in d["relations"]):
                        d["relations"].append({"kind": kind, "doc": td["id"]})
        # зачёркнутое
        if p.struck.strip():
            st = prepare_text(p.marked or p.struck)
            regions = [(m.start(), m.end()) for m in re.finditer("\ue000[^\ue001]*\ue001?", st)]
            for r in extract(st):
                if r.has_requisites and not r.npa and (not regions or any(a < r.end and r.start + len(r.type_text) - 1 < b or a <= r.start < b or (a < r.end <= b) for a, b in regions)):
                    an.struck.append({"para": pi, "type": doctypes.by_id(r.type_id).name, "type_id": r.type_id,
                                      "numbers": [n["num"] for n in r.numbers], "date": r.date,
                                      "snippet": _snippet(st, r.start, r.end, 80).replace("\ue000", "[").replace("\ue001", "]")})

    # упоминания по сокращениям «(далее — Договор займа)»
    for alias, d in alias_defs:
        rx = stem_regex(alias)
        if not rx:
            continue
        flags = 0 if alias[:1].isupper() else re.IGNORECASE
        try:
            pat = re.compile(r"(?<![\w" + KZ_LETTERS + r"])" + rx + r"(?![\w" + KZ_LETTERS + r"])", flags)
        except re.error:
            continue
        an.aliases[alias] = d["id"]
        for pi, text in enumerate(prepared):
            if an.list_found and li <= pi < le:
                continue
            for m in pat.finditer(text):
                if any(mm["para"] == pi and mm["start"] <= m.start() < mm["end"] + 60 for mm in d["mentions"]):
                    continue
                # «пункт 8.1.2 Договора займа» — отсылка к части уже известного документа
                part = bool(re.search(r"(?:п\.|пп\.|пункт\w*|подпункт\w*|раздел\w*|стать\w*|приложени\w*\s*№?\s*\d*)\s*[\d.]*\s*$", text[max(0, m.start() - 40):m.start()], re.I))
                d["mentions"].append({"para": pi, "start": m.start(), "end": m.end(), "section": paras[pi].section,
                                      "snippet": _snippet(text, m.start(), m.end()), "sentence": _sentence(text, m.start(), m.end()),
                                      "text": m.group(0), "alias": True, "part": part})
    # пункты перечня
    if an.list_found:
        items = parse_list_items(paras, li, le, head_rest)
        for it in items:
            itext = prepare_text(it["text"])
            refs = [r for r in extract(itext) if not r.npa]
            it["doc_ids"] = []
            mention = {"para": li, "start": 0, "end": 0, "section": "Приложения", "snippet": it["text"][:300],
                       "sentence": it["text"][:300], "text": it["text"][:120], "in_list": True}
            with_req = [r for r in refs if r.has_requisites]
            for r in with_req:
                author, addressee = author_addressee(itext, r.start, r.start + len(r.type_text), r.end, pm)
                d = merger.add(r, author, addressee, dict(mention), "list")
                if d["id"] not in it["doc_ids"]:
                    it["doc_ids"].append(d["id"])
            if not with_req:
                body = COPY_PREFIX_RE.sub("", itext)
                tms = doctypes.find_types(body)
                tm = tms[0] if tms else None
                type_id = tm.type.id if tm else "prochee"
                author = ""
                for s, e, role, case in pm.find(body):
                    author = role
                    break
                d = {
                    "id": f"D{len(merger.docs) + 1:03d}", "type_id": type_id,
                    "type_name": doctypes.by_id(type_id).name if tm else "Документ",
                    "qualifier": body[:120], "numbers": [], "date": "", "date_raw": "", "date_valid": True,
                    "dates_seen": [], "numbers_seen": [], "in_date": "", "author": author, "addressee": "",
                    "relations": [], "mentions": [mention], "list_items": [], "app_refs": [], "source": "list",
                    "status": "proposed", "flags": {"no_requisites": True}, "summary": "", "summary_manual": False,
                    "files": [], "alias": "", "_keys": [], "_in_keys": [],
                }
                merger.docs.append(d)
                it["doc_ids"].append(d["id"])
            if len(it["doc_ids"]) > 1 and not it.get("count"):
                it["count_from_text"] = len(it["doc_ids"])
        an.items = items
        for it in items:
            for did in it["doc_ids"]:
                d = next(x for x in merger.docs if x["id"] == did)
                if it["number"] not in d["list_items"]:
                    d["list_items"].append(it["number"])

    # финальная обработка документов
    for d in merger.docs:
        d["date_conflict"] = len(set(d["dates_seen"])) > 1
        if d["flags"].get("absent_mention") and all(m.get("in_list") is not True for m in d["mentions"]):
            # упомянут как отсутствующий во всех упоминаниях с реквизитами?
            d["status"] = "absent"
        text_mentions = [m for m in d["mentions"] if not m.get("in_list")]
        if text_mentions and not d["summary"]:
            d["summary"] = text_mentions[0]["sentence"][:300]
        elif d["mentions"]:
            d["summary"] = d["mentions"][0]["snippet"][:300]
        # приложения к договору — «входит в состав»
        if d["type_id"] == "prilozhenie_dogovora" and any(r["kind"] == "part_of" for r in d["relations"]):
            d["flags"]["component"] = True
        d.pop("_in_keys", None)
    an.registry = merger.docs
    for d in an.registry:
        d.pop("_keys", None)
        d["title"] = doc_title(d)
    an.main_date = main_document_date(paras)
    an.checks = run_checks(an, doc_kind)
    return an


def doc_title(d: dict) -> str:
    name = d.get("type_name") or doctypes.by_id(d["type_id"]).name
    q = d.get("qualifier", "")
    if q and d["type_id"] in ("dogovor", "akt", "dogovor_obesp", "spravka", "zaklyuchenie", "protokol", "reshenie", "prikaz", "raschet", "grafik", "vypiska", "postanovlenie_akimata", "razreshenie", "prochee") and not d["flags"].get("no_requisites"):
        qw = [w for w in q.split() if w.lower() not in ("истца", "ответчика", "третьего", "лица")][:4]
        if qw and not re.match(r"^[A-ZА-Я«\"]", qw[0]):
            name = f"{name} {' '.join(qw)}"
    if d["flags"].get("no_requisites"):
        return d.get("qualifier") or name
    parts = [name]
    own = [n["num"] for n in d["numbers"] if n["kind"] in ("own", "alt")]
    if own:
        parts.append("№ " + own[0] + (f" (№ {own[1]})" if len(own) > 1 else ""))
    if d.get("date"):
        parts.append("от " + iso_to_ru(d["date"]) + " г.")
    elif d.get("date_raw") and not d.get("date_valid", True):
        parts.append("от " + d["date_raw"])
    ins = [n["num"] for n in d["numbers"] if n["kind"] == "in"]
    if ins:
        parts.append(f"(вх. № {ins[0]}" + (f" от {iso_to_ru(d['in_date'])} г." if d.get("in_date") else "") + ")")
    return " ".join(parts)


def main_document_date(paras: list[Para]) -> str:
    paras = [p for p in paras if not p.footnote]
    tail = paras[-25:] if len(paras) > 25 else paras
    for p in reversed(tail):
        ds = [d for d in find_dates(p.text) if d.valid]
        if ds and len(p.text) < 120:
            return ds[-1].iso
    for p in paras[:15]:
        ds = [d for d in find_dates(p.text) if d.valid]
        if ds and len(p.text) < 80:
            return ds[0].iso
    return ""


def _w(level: str, code: str, text: str, **kw) -> dict:
    d = {"level": level, "code": code, "text": text}
    d.update(kw)
    return d


def run_checks(an: Analysis, doc_kind: str) -> list[dict]:
    checks: list[dict] = []
    by_id = {d["id"]: d for d in an.registry}
    today = dt.date.today().isoformat()
    main_date = an.main_date or today
    for d in an.registry:
        if d["status"] == "absent":
            continue
        t = d["title"]
        paras_m = sorted({m["para"] + 1 for m in d["mentions"] if not m.get("in_list")})
        where = f" (абзацы: {', '.join(map(str, paras_m[:8]))})" if paras_m else ""
        if d.get("date_conflict"):
            checks.append(_w("red", "date_conflict", f"{t}: упомянут с разными датами — {', '.join(iso_to_ru(x) for x in d['dates_seen'])}{where}", doc=d["id"]))
        if not d.get("date_valid", True):
            checks.append(_w("red", "date_invalid", f"{t}: невозможная дата «{d.get('date_raw')}»{where}", doc=d["id"]))
        if d.get("date"):
            if d["date"] > today:
                checks.append(_w("red", "date_future", f"{t}: дата в будущем{where}", doc=d["id"]))
            elif d["date"] > main_date:
                checks.append(_w("yellow", "date_after_main", f"{t}: дата позже даты основного документа ({iso_to_ru(main_date)}){where}", doc=d["id"]))
        for rel in d["relations"]:
            o = by_id.get(rel["doc"])
            if not o or not d.get("date") or not o.get("date"):
                continue
            if rel["kind"] == "reply_to" and d["date"] < o["date"]:
                checks.append(_w("red", "reply_before", f"{t} датирован раньше документа, на который отвечает: {o['title']}", doc=d["id"]))
            if rel["kind"] == "part_of" and d["date"] < o["date"]:
                checks.append(_w("red", "part_before", f"{t} датирован раньше основного документа: {o['title']}", doc=d["id"]))
        if d["flags"].get("merge_doubt"):
            checks.append(_w("yellow", "merge_doubt", f"{t}: упоминания объединены с сомнением — проверьте, один ли это документ", doc=d["id"]))
    if an.list_found:
        nums = []
        for it in an.items:
            try:
                nums.append(int(it["number"]))
            except ValueError:
                pass
        seen = set()
        for n in nums:
            if n in seen:
                checks.append(_w("yellow", "list_dup", f"В перечне приложений повторяется номер пункта {n}"))
            seen.add(n)
        if nums:
            missing = [x for x in range(1, max(nums) + 1) if x not in seen]
            if missing:
                checks.append(_w("yellow", "list_gap", f"Разрыв в нумерации перечня: нет пунктов {', '.join(map(str, missing[:20]))}"))
        for d in an.registry:
            if d["status"] == "absent" or d["flags"].get("component"):
                continue
            in_text = [m for m in d["mentions"] if not m.get("in_list")]
            if in_text and not d["list_items"] and d["source"] == "text":
                rel_parent_in_list = any(by_id.get(r["doc"], {}).get("list_items") for r in d["relations"] if r["kind"] == "part_of")
                if not rel_parent_in_list:
                    checks.append(_w("yellow", "not_in_list", f"{d['title']}: упомянут в тексте, но нет в перечне приложений", doc=d["id"]))
            if d["app_refs"]:
                li_nums = {str(x) for x in d["list_items"]}
                for a in d["app_refs"]:
                    if str(a) not in li_nums:
                        where_l = f"в перечне — пункт {', '.join(d['list_items'])}" if d["list_items"] else "в перечне документа нет"
                        checks.append(_w("red", "app_ref_mismatch", f"{d['title']}: в тексте указано «приложение № {a}», а {where_l}", doc=d["id"]))
        for it in an.items:
            docs = [by_id[x] for x in it["doc_ids"] if x in by_id]
            if docs and all(doctypes.by_id(dd["type_id"]).group in ("gosposhlina", "uchred") for dd in docs):
                continue
            if docs and not any(any(not m.get("in_list") for m in dd["mentions"]) for dd in docs):
                checks.append(_w("info", "item_not_in_text", f"Пункт {it['number']} перечня не упомянут в тексте: {it['text'][:90]}", item=it["number"]))
    else:
        checks.append(_w("info", "no_list", "В основном документе не найден раздел «Приложения» — предложен режим «Составить перечень»"))
    for s in an.struck:
        checks.append(_w("info", "struck_ref", f"Ссылка в зачёркнутом/удалённом тексте (не учтена): {s['type']} {' '.join('№ ' + n for n in s['numbers'])} {iso_to_ru(s['date'])}".strip()))
    return checks


def chronology(registry: list[dict]) -> list[dict]:
    """Хронология (раздел 4.8): по дате; при равной дате — договор, ДС, письма по номеру, платежи."""
    def num_key(d):
        own = [n["num"] for n in d["numbers"] if n["kind"] in ("own", "alt")]
        if not own:
            return (1, 0, "")
        m = re.search(r"\d+", own[0])
        return (0, int(m.group(0)) if m else 0, own[0])

    def key(d):
        date = d.get("date") or d.get("file_date") or ""
        return (0 if date else 1, date, doctypes.by_id(d["type_id"]).order, num_key(d))

    rows = [d for d in registry if d["status"] not in ("excluded",)]
    return sorted(rows, key=key)
