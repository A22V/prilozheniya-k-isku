"""Реквизиты самого файла (раздел 5.2): вид, собственный номер и дата (а не упомянутые внутри),
входящий штамп, автор, суммы, БИН; целостность многостраничных документов (5.3); границы документов в общем скане."""
from __future__ import annotations

import re

from . import doctypes
from .dates import find_dates
from .refs import NPA_NUM_RE, NUM_RE, extract
from .textnorm import norm_number, prepare_text

OUT_NUM_RE = re.compile(r"(?:Исх|ИСХ|исх|Исходящ\w*|Шығ\w*|ШЫҒ\w*|Out)\.?\s*(?:№|N|No\.?)\s*(?P<num>[^\s,;]+(?:\s?/\s?[^\s,;]+)?)", re.UNICODE)
IN_NUM_RE = re.compile(r"(?:Вх|ВХ|вх|Входящ\w*|Кіріс\w*|КІРІС\w*|Рег)\.?\s*(?:№|N|No\.?)\s*(?P<num>[^\s,;)]+)", re.UNICODE)
REF_CONTEXT_RE = re.compile(r"(?:\b(?:на|к|по|согласно|во\s+исполнение|в\s+ответ\s+на|относительно|в\s+соответствии\s+с|на\s+основании|в\s+рамках)\s+(?:[\w«»\".-]+\s+){0,3}(?:исх\.?\s*|вх\.?\s*)?|\b(?:вх|входящ\w*|рег)\.?\s*)$", re.IGNORECASE)
AMOUNT_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[  ]\d{3})+|\d{4,})(?:[.,](\d{2}))?(?![\d])")
BIN_RE = re.compile(r"(?<!\d)(\d{12})(?!\d)")
PAGE_NUM_RES = [
    re.compile(r"(?:стр\.?|страница|лист|page|бет)\s*(\d{1,4})\s*(?:из|of|/|-тен)\s*(\d{1,4})", re.IGNORECASE),
    re.compile(r"^\s*[-–—]\s*(\d{1,4})\s*[-–—]\s*$"),
    re.compile(r"(?:стр\.?|страница|лист|page)\s*(\d{1,4})\b", re.IGNORECASE),
    re.compile(r"^\s*(\d{1,4})\s*(?:бет)?\s*$"),
]
CLAUSE_RE = re.compile(r"^\s*(\d{1,2})\.(\d{1,2})?\.?\s", re.M)


def _clean_num(n: str) -> str:
    return n.strip().rstrip(".,;:)»\"")


def file_requisites(res: dict, name: str = "", folder: str = "", parties: list[dict] | None = None) -> dict:
    """Реквизиты файла по результату extract_file."""
    pages = res.get("pages", [])
    first = pages[0] if pages else {}
    head = first.get("header") or ""
    text0 = first.get("text") or ""
    lines = [ln.strip() for ln in (text0 or head).splitlines() if ln.strip()]
    head_lines = lines[:30]
    head_text = prepare_text("\n".join(head_lines))
    full = "\n".join(p.get("text", "") for p in pages)
    meta = res.get("meta", {})
    if meta.get("headers_footers"):
        head_text = prepare_text(meta["headers_footers"]) + "\n" + head_text
    req: dict = {"type_id": "", "numbers": [], "date": "", "in_numbers": [], "in_date": "", "mentioned": [],
                 "mentioned_dates": [], "amounts": [], "bins": [], "author": "", "title": "", "kw": [], "hints": {}}
    # вид — по заголовку
    t = doctypes.detect_title("\n".join(head_lines))
    if t:
        req["type_id"] = t.id
    if res.get("kind") in ("eml", "msg"):
        req["type_id"] = "pismo"
        if meta.get("email_date_iso"):
            req["date"] = meta["email_date_iso"]
    is_mail = res.get("kind") in ("eml", "msg")
    # исходящий номер (письма)
    for i, ln in enumerate([] if is_mail else head_lines[:20]):
        m = OUT_NUM_RE.search(ln)
        if m and REF_CONTEXT_RE.search((head_lines[i - 1][-40:] + " " if i else "") + ln[:m.start()] + "исх. "):
            continue
        if m:
            num = _clean_num(m.group("num"))
            if num and any(c.isdigit() for c in num):
                req["numbers"].append(num)
                ds = find_dates(ln[m.end():m.end() + 40]) or (find_dates(head_lines[i + 1]) if i + 1 < len(head_lines) else [])
                if ds and ds[0].valid:
                    req["date"] = ds[0].iso
                if not req["type_id"] or req["type_id"] in ("dogovor",):
                    req["type_id"] = req["type_id"] or "pismo"
                break
    # номер в строке заголовка: «ДОГОВОР ЗАЙМА № 45-12/24», «ПЛАТЕЖНОЕ ПОРУЧЕНИЕ № 101»
    if not req["numbers"] and not is_mail:
        ti = None
        if t is not None:
            for i, ln in enumerate(head_lines[:15]):
                if any(p.search(ln.upper()) for p in t.title):
                    ti = i
                    break
        scan_lines = range(ti, min(ti + 3, len(head_lines))) if ti is not None else range(0, min(4, len(head_lines)))
        for i in scan_lines:
            ln = head_lines[i]
            prev_tail = head_lines[i - 1][-50:] + " " if i > 0 else ""
            for m in NUM_RE.finditer(ln):
                before = ln[:m.start()]
                ctx = (prev_tail if not before.strip() else "") + before
                if REF_CONTEXT_RE.search(ctx) or re.match(r"^\W{0,3}к\s", ln, re.I):
                    continue
                if re.search(r"(?:БИН|ИИН|ИИК|БИК|КБК|счет|сч\.|тел|кадастр)\w*\s*$", before, re.I):
                    continue
                num = _clean_num(m.group("num"))
                if num and NPA_NUM_RE.search(num):
                    continue  # «№ 342-VI» — номер закона, а не документа
                if num:
                    req["numbers"].append(num)
                    ds = find_dates(ln[m.end():])
                    if ds and ds[0].valid:
                        req["date"] = ds[0].iso
                    break
            if req["numbers"]:
                if not req["date"]:
                    for ln2 in head_lines[i + 1:i + 5]:
                        if re.match(r"^\W{0,3}к\s", ln2, re.I) or REF_CONTEXT_RE.search(ln2[:30]):
                            continue
                        ds = [d for d in find_dates(ln2) if d.valid]
                        if ds:
                            req["date"] = ds[0].iso
                            break
                break
    # дата без номера: акт осмотра «г. Алматы 19.11.2025 г.», «Дата 25.11.2026»
    if not req["date"]:
        for ln in head_lines[:10]:
            if re.match(r"^\W{0,3}к\s", ln, re.I) or re.search(r"\b(?:по|к|на)\s+(?:\w+\s+){0,2}(?:договор|контракт|письм|претензи)\w*", ln, re.I):
                continue
            ds = [d for d in find_dates(ln) if d.valid]
            if ds and not re.search(r"(?:№|N)\s*\S+\s*от\s*$", ln[:ds[0].start]) or (ds and re.search(r"^(?:дата|г\.|от|«)", ln.strip(), re.I)):
                req["date"] = ds[0].iso
                break
    # входящий штамп
    for m in IN_NUM_RE.finditer(prepare_text(full)):
        num = _clean_num(m.group("num"))
        if num and any(c.isdigit() for c in num) and num not in req["in_numbers"]:
            req["in_numbers"].append(num)
            tail = prepare_text(full)[m.end():m.end() + 40]
            ds = find_dates(tail)
            if ds and ds[0].valid and not req["in_date"]:
                req["in_date"] = ds[0].iso
    # упомянутые внутри документы
    own_norm = {norm_number(n) for n in req["numbers"]}
    in_norm = {norm_number(n) for n in req["in_numbers"]}
    body = prepare_text(full[:60000])
    for r in extract(body):
        for n in r.numbers:
            k = norm_number(n["num"])
            if k and k not in own_norm and k not in in_norm and k not in req["mentioned"]:
                req["mentioned"].append(k)
        if r.date and r.date not in req["mentioned_dates"]:
            req["mentioned_dates"].append(r.date)
    # суммы, БИН
    for m in AMOUNT_RE.finditer(full[:60000]):
        v = re.sub(r"[  ]", "", m.group(1))
        if len(v) >= 4 and not re.fullmatch(r"(?:19|20)\d{2}", v) and len(v) <= 15:
            if v not in req["amounts"]:
                req["amounts"].append(v)
    req["amounts"] = req["amounts"][:200]
    bins = BIN_RE.findall(head_text + "\n" + full[:20000])
    req["bins"] = list(dict.fromkeys(bins))[:20]
    # автор: БИН или наименование в шапке
    if parties:
        top = "\n".join(head_lines[:6]).lower()
        top_bins = BIN_RE.findall("\n".join(head_lines[:6]))
        for p in parties:
            if p.get("bin") and p["bin"] in top_bins:
                req["author"] = p["role"]
                break
        if not req["author"]:
            for p in parties:
                for syn in [p.get("name", "")] + list(p.get("synonyms", [])):
                    core = re.sub(r"^(?:ТОО|АО|ИП)\s*", "", syn or "").strip("«»\" ").lower()
                    if len(core) >= 4 and core in top and core not in ("истец", "ответчик"):
                        req["author"] = p["role"]
                        break
                if req["author"]:
                    break
        if not req["author"] and re.search(r"прокуратур|прокурор", top):
            req["author"] = "Прокурор"
    req["title"] = head_lines[0][:120] if head_lines else ""
    # ключевые слова (основы) для контекстного сравнения
    words = re.findall(r"[а-яёәғқңөұүһі]{5,}", full[:20000].lower())
    req["kw"] = sorted({w[:6] for w in words})[:1500]
    # слабые подсказки: имя файла и папки
    hint_text = prepare_text(f"{folder} / {name}")
    req["hints"]["name_numbers"] = [norm_number(m.group("num")) for m in NUM_RE.finditer(hint_text)] + \
        [norm_number(x) for x in re.findall(r"(?<![\d.])(\d{2,}(?:[-_/]\d+)*)(?![\d.])", name.replace("_", "-"))]
    ht = doctypes.find_types(name.replace("_", " "))
    req["hints"]["name_type"] = ht[0].type.id if ht else ""
    nd = find_dates(name.replace("_", "."))
    req["hints"]["name_date"] = nd[0].iso if nd and nd[0].valid else ""
    return req


# --------------------------------------------------------------------------- целостность страниц

def page_integrity(res: dict) -> list[dict]:
    """Пропущенные/лишние листы по нумерации и по стыкам текста (раздел 5.3)."""
    pages = res.get("pages", [])
    n = len(pages)
    if n < 2 or any(p.get("source") == "pending_ocr" for p in pages):
        if n >= 1:
            # даже для одной страницы: «стр. 1 из 4»
            nums = _page_numbers(pages)
            totals = {t for _, _, t in nums if t}
            if totals and max(totals) > n and not any(p.get("source") == "pending_ocr" for p in pages):
                return [{"code": "pages_total", "level": "red", "text": f"По нумерации листов документ из {max(totals)} стр., а в файле {n}"}]
        return []
    out: list[dict] = []
    nums = _page_numbers(pages)
    if len(nums) >= max(2, n // 2):
        seq = [num for _, num, _ in nums]
        idxs = [i for i, _, _ in nums]
        totals = {t for _, _, t in nums if t}
        missing, dups, disorder = [], [], False
        for a, b in zip(seq, seq[1:]):
            if b == a:
                dups.append(a)
            elif b > a + 1:
                missing.extend(range(a + 1, b))
            elif b < a:
                disorder = True
        if seq and seq[0] > 1 and seq[0] <= 3 and idxs[0] == 0:
            missing = list(range(1, seq[0])) + missing
        if totals:
            tot = max(totals)
            if seq and seq[-1] < tot:
                missing.extend(range(seq[-1] + 1, tot + 1))
        if missing:
            out.append({"code": "missing_pages", "level": "red",
                        "text": f"Возможно, пропущены листы: {', '.join(map(str, sorted(set(missing))[:20]))} (по нумерации страниц)",
                        "pages": sorted(set(missing))})
        if dups:
            out.append({"code": "dup_pages", "level": "yellow", "text": f"Повтор номеров страниц: {', '.join(map(str, sorted(set(dups))))}"})
        if disorder:
            out.append({"code": "page_order", "level": "yellow", "text": "Нарушен порядок страниц (по нумерации)"})
        if out:
            return out
        if seq and not missing and not dups:
            return []
    # без нумерации — стык по тексту и нумерации пунктов
    for i in range(n - 1):
        a = (pages[i].get("text") or "").rstrip()
        b = (pages[i + 1].get("text") or "").lstrip()
        if not a or not b:
            continue
        a_lines = [ln for ln in a.splitlines() if ln.strip() and not _is_page_marker(ln)]
        b_lines = [ln for ln in b.splitlines() if ln.strip() and not _is_page_marker(ln)]
        if not a_lines or not b_lines:
            continue
        last, first = a_lines[-1].strip(), b_lines[0].strip()
        reason = ""
        if last.endswith("-") and first[:1].isupper():
            reason = "страница заканчивается переносом слова, а следующая начинается не с продолжения"
        ca = [(int(m.group(1)), int(m.group(2) or 0)) for m in CLAUSE_RE.finditer(a)]
        cb = [(int(m.group(1)), int(m.group(2) or 0)) for m in CLAUSE_RE.finditer(b)]
        # распознавание часто не видит номер пункта («6.» → «б.») — по сканам проверяем только явный разрыв в 2+ пункта
        ocr_pages = pages[i].get("source") == "ocr" or pages[i + 1].get("source") == "ocr"
        if ca and cb:
            (ma, sa), (mb, sb) = ca[-1], cb[0]
            gap = 2 if ocr_pages else 1
            if mb > ma + gap or (not ocr_pages and mb == ma and sb > sa + 1 and sa > 0):
                reason = reason or f"нумерация пунктов прерывается: {ma}.{sa or ''} → {mb}.{sb or ''}"
        if reason:
            out.append({"code": "page_seam", "level": "yellow", "text": f"Возможно, пропущена страница между листами {i + 1} и {i + 2}: {reason}",
                        "seam": [last[-120:], first[:120]], "pages": [i + 1, i + 2]})
    return out


def _is_page_marker(line: str) -> bool:
    return any(rx.search(line.strip()) for rx in PAGE_NUM_RES[:2]) or bool(PAGE_NUM_RES[1].match(line.strip()))


def _page_numbers(pages: list[dict]) -> list[tuple[int, int, int | None]]:
    out = []
    for i, p in enumerate(pages):
        lines = [ln.strip() for ln in (p.get("text") or "").splitlines() if ln.strip()]
        cand = lines[:3] + lines[-3:]
        found = None
        for rx_i, rx in enumerate(PAGE_NUM_RES):
            for ln in (lines[-3:] + lines[:3]) if rx_i != 3 else cand:
                if rx_i == 3 and len(lines) < 4:
                    continue
                m = rx.search(ln)
                if m:
                    num = int(m.group(1))
                    tot = int(m.group(2)) if m.lastindex and m.lastindex >= 2 and m.group(2) else None
                    if 0 < num < 2000 and (tot is None or num <= tot):
                        found = (i, num, tot)
                        break
            if found:
                break
        if found:
            out.append(found)
    return out


# --------------------------------------------------------------------------- несколько документов в одном файле

def find_segments(res: dict, parties: list[dict] | None = None) -> list[dict]:
    """Границы документов в общем скане: страница с бланком/исходящим номером/заголовком начинает новый документ."""
    pages = res.get("pages", [])
    if len(pages) < 2:
        return []
    starts = []
    for i, p in enumerate(pages):
        txt = p.get("text") or ""
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()][:14]
        if not lines:
            continue
        head = "\n".join(lines)
        own = None
        for ln in lines:
            m = OUT_NUM_RE.search(ln)
            if m:
                own = _clean_num(m.group("num"))
                break
        title = doctypes.detect_title(head)
        if own or (title and i > 0 and _title_on_top(lines, title)):
            starts.append((i, own, title.id if title else ""))
    if len(starts) < 2:
        return []
    # только если номера/заголовки различаются
    keys = {(o or "") + "|" + t for _, o, t in starts}
    if len(keys) < 2:
        return []
    segs = []
    if starts[0][0] != 0:
        starts.insert(0, (0, None, ""))
    for k, (pi, own, tid) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(pages)
        sub = {"kind": res.get("kind"), "pages": pages[pi:end], "meta": {}}
        segs.append({"pages": list(range(pi, end)), "req": file_requisites(sub, parties=parties)})
    return segs


def _title_on_top(lines: list[str], t) -> bool:
    for ln in lines[:6]:
        if any(p.search(ln.upper()) for p in t.title) and len(ln) < 80:
            return True
    return False


# --------------------------------------------------------------------------- подписи на листах

def unsigned_pages(path, kind: str, n_pages: int, max_pages: int = 60) -> list[int]:
    """Листы без рукописной подписи/визы внизу (эвристика по «чернилам» в нижней четверти листа)."""
    from .extract import page_image
    out = []
    try:
        import numpy as np
    except Exception:  # noqa: BLE001
        return out
    for i in range(min(n_pages, max_pages)):
        img = page_image(path, kind, i, dpi=60)
        if img is None:
            continue
        g = np.asarray(img.convert("L"), dtype="float32")
        h, w = g.shape
        band = g[int(h * 0.62):int(h * 0.93), int(w * 0.08):int(w * 0.95)]
        ink = (band < 150).mean()
        if ink < 0.0006:
            out.append(i + 1)
    return out
