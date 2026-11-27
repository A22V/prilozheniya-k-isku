"""Модуль Г: перечень приложений — режимы «перечень уже есть» и «составить», формулировки по шаблонам,
короткие названия, проверка полноты пунктов, чек-лист обязательных приложений, вывод текста и DOCX,
вставка перечня в копию основного документа."""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

from lxml import etree

from . import config, doctypes
from .dates import iso_to_ru
from .textnorm import translit

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _tpl():
    return config.load("templates")


def _fill(template: str, values: dict) -> str:
    """Шаблон «Письмо{ Автора}{ исх. № Номер}» — фигурные скобки с пустым значением пропускаются целиком."""
    def rep(m):
        inner = m.group(1)
        for key, val in values.items():
            if key in inner:
                if not val:
                    return ""
                return inner.replace(key, str(val))
        return inner
    out = re.sub(r"\{([^{}]*)\}", rep, template)
    return re.sub(r"\s{2,}", " ", out).strip()


def item_text_for_docs(docs: list[dict]) -> str:
    t = _tpl()
    gen = t.get("authors_genitive", {})
    if not docs:
        return ""
    if len(docs) == 1:
        d = docs[0]
        if d.get("flags", {}).get("no_requisites"):
            return d.get("qualifier") or d.get("title", "")
        tid = d["type_id"]
        tpl = t["items"].get(tid, t["items"]["default"])
        own = [n["num"] for n in d.get("numbers", []) if n["kind"] in ("own", "alt")]
        q = d.get("qualifier", "") if tid in ("dogovor", "akt", "dogovor_obesp", "spravka", "zaklyuchenie", "protokol", "reshenie") else ""
        q = " ".join(w for w in q.split() if w.lower() not in ("истца", "ответчика"))[:60]
        vals = {"Вид": d.get("type_name") or doctypes.by_id(tid).name, "Квалификатор": q,
                "Номер": own[0] if own else "", "Дата": iso_to_ru(d.get("date", "")),
                "Автора": gen.get(d.get("author", ""), "")}
        return _fill(tpl, vals)
    # серия однотипных
    tid = docs[0]["type_id"]
    dt = doctypes.by_id(tid)
    nums = [([n["num"] for n in d["numbers"] if n["kind"] in ("own", "alt")] or [""])[0] for d in docs]
    dates = {d.get("date", "") for d in docs}
    if len(dates) == 1:
        tpl = t["items"]["series"]
        txt = _fill(tpl, {"Множ": dt.plural, "Квалификатор": "", "Номера": ", ".join(n for n in nums if n), "N": len(docs)})
        d0 = docs[0].get("date")
        if d0:
            txt = txt.replace(" (всего", f" от {iso_to_ru(d0)} г. (всего")
        return txt
    parts = []
    for d, n in zip(docs, nums):
        s = (f"№ {n}" if n else "") + (f" от {iso_to_ru(d['date'])} г." if d.get("date") else "")
        parts.append(s.strip())
    return _fill(t["items"]["series_dated"], {"Множ": dt.plural, "Квалификатор": "", "НомераСДатами": ", ".join(parts), "N": len(docs)})


def short_name(text: str, docs: list[dict] | None = None, max_len: int | None = None) -> str:
    """Короткое название пункта для папки: вид + ключевое слово + номер, до 40 символов."""
    max_len = max_len or int(_tpl().get("short_max", 40))
    if docs:
        d = docs[0]
        dt = doctypes.by_id(d["type_id"])
        base = (dt.plural if len(docs) > 1 else dt.short).replace(" ", "_")
        if d.get("flags", {}).get("no_requisites"):
            t = re.sub(r"^\s*(?:копи[яи]|оригинал)\s+", "", text, flags=re.I)
            t = re.sub(r"\(\s*\d+\s*(?:шт|фото|экз|л)\w*\.?\s*\)", "", t)
            words = re.findall(r"[A-Za-zА-Яа-яЁё" + "әғқңөұүһіӘҒҚҢӨҰҮҺІ" + r"0-9]+", t)
            return _cut("_".join(words[:4]), max_len)
        q = [w for w in re.findall(r"[А-Яа-яЁё]{4,}", d.get("qualifier", "")) if w.lower() not in ("истца", "ответчика")][:1]
        own = [n["num"] for n in d.get("numbers", []) if n["kind"] in ("own", "alt")]
        if d["type_id"] in ("pismo", "otvet", "pretenziya", "uvedomlenie", "trebovanie") and d.get("author") and len(docs) == 1:
            q = [(_tpl().get("authors_genitive", {}) or {}).get(d["author"], "")] if d.get("author") else q
            q = [x for x in q if x]
        parts = [base] + q
        if len(docs) == 1 and not own and d.get("date"):
            parts.append("от_" + iso_to_ru(d["date"]))
        if len(docs) == 1 and own:
            parts.append(own[0])
        elif len(docs) > 1:
            parts.append(f"{len(docs)}_шт")
        name = "_".join(parts)
        if any(r["kind"] == "part_of" for r in d.get("relations", [])) and len(docs) > 1:
            name += "_к_договору"
        return _cut(sanitize_component(name), max_len)
    words = re.findall(r"\w+", text)
    return _cut("_".join(words[:5]), max_len)


def _cut(s: str, n: int) -> str:
    s = s.strip("_ .")
    if len(s) <= n:
        return s
    cut = s[:n]
    if "_" in cut[n // 2:]:
        cut = cut[:cut.rfind("_")]
    return cut.strip("_ .")


WIN_FORBIDDEN = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def sanitize_component(name: str, spaces_to_underscore: bool = True, do_translit: bool = False) -> str:
    """Имя файла/папки, допустимое в Windows: «/» в номере → «-», кавычки убираются, без точки/пробела в конце."""
    s = name.replace("/", "-").replace("\\", "-")
    s = re.sub(r"[«»\"“”„'?*:<>|]", "", s)
    s = WIN_FORBIDDEN.sub("-", s)
    s = s.replace("\n", " ")
    if spaces_to_underscore:
        s = re.sub(r"\s+", "_", s)
    s = re.sub(r"_+", "_", s)
    s = re.sub(r"-{2,}", "-", s)
    s = re.sub(r"-_|_-", "_", s)
    s = s.strip(" ._-")
    if do_translit:
        s = translit(s)
    if s.upper().split(".")[0] in RESERVED:
        s = "_" + s
    return s or "файл"


# --------------------------------------------------------------------------- составление перечня

def compose_items(project: dict, order: str = "mention", include_proposed: bool = True) -> list[dict]:
    """Режим «Составить перечень»: пункты из подтверждённых (и, по желанию, предложенных) документов реестра."""
    t = _tpl()
    merge_series = t.get("merge_series", True)
    reg = [d for d in project["registry"] if d["status"] == "confirmed" or (include_proposed and d["status"] == "proposed")]
    reg = [d for d in reg if not d.get("flags", {}).get("component") and d.get("status") != "absent"]
    # приложения к договору и ДС — рядом с договором

    def first_mention(d):
        ms = [m for m in d.get("mentions", []) if not m.get("in_list")]
        return min(((m["para"], m["start"]) for m in ms), default=(10 ** 6, 0))

    group_order = {g["id"]: i for i, g in enumerate(t.get("groups", []))}
    if order == "chrono":
        reg.sort(key=lambda d: (d.get("date") or "9999", doctypes.by_id(d["type_id"]).order))
    elif order == "groups":
        reg.sort(key=lambda d: (group_order.get(doctypes.by_id(d["type_id"]).group, 99), d.get("date") or "9999", first_mention(d)))
    elif order == "mention":
        reg.sort(key=first_mention)
    # серии: соседние документы одного вида, упомянутые вместе
    groups: list[list[dict]] = []
    for d in reg:
        if (merge_series and groups and groups[-1][0]["type_id"] == d["type_id"]
                and d["type_id"] in ("platezhka", "pretenziya", "dop_soglashenie", "schet_faktura", "akt", "nakladnaya", "kvitanciya", "specifikaciya")
                and not d.get("flags", {}).get("no_requisites") and not groups[-1][0].get("flags", {}).get("no_requisites")):
            groups[-1].append(d)
        else:
            groups.append([d])
    items = []
    old = {tuple(it.get("doc_ids", [])): it for it in project.get("items", [])}
    for i, g in enumerate(groups, 1):
        ids = [d["id"] for d in g]
        prev = old.get(tuple(ids))
        text = prev["text"] if prev and prev.get("text_manual") else item_text_for_docs(g)
        it = {"number": str(i), "text": text, "doc_ids": ids, "source": "composed",
              "group": doctypes.by_id(g[0]["type_id"]).group, "count": len(g) if len(g) > 1 else None}
        if prev and prev.get("text_manual"):
            it["text_manual"] = True
        if prev and prev.get("short_manual"):
            it["short"], it["short_manual"] = prev["short"], True
        items.append(it)
    return items


def ensure_short_names(project: dict) -> None:
    by_id = {d["id"]: d for d in project["registry"]}
    for it in project.get("items", []):
        if it.get("short_manual") and it.get("short"):
            continue
        docs = [by_id[x] for x in it.get("doc_ids", []) if x in by_id]
        it["short"] = short_name(it.get("text", ""), docs)


def item_completeness(project: dict) -> list[dict]:
    """Проверка полноты пунктов: «ДС № 1–5» → 5 документов; «9 фотографий», «на 5 л.»."""
    warns = []
    by_id = {d["id"]: d for d in project["registry"]}
    files = project.get("files", {})
    for it in project.get("items", []):
        docs = [by_id[x] for x in it.get("doc_ids", []) if x in by_id]
        bound = [d for d in docs if d.get("files")]
        if docs and len(bound) < len(docs) and len(docs) > 1:
            warns.append({"level": "red", "code": "item_incomplete", "item": it["number"],
                          "text": f"Пункт {it['number']}: найдено {len(bound)} из {len(docs)} документов"})
        if it.get("count"):
            nb = sum(len(d.get("files", [])) for d in docs) if not any(
                files.get(b["target"].split("#")[0], {}).get("series") for d in docs for b in d.get("files", [])) else None
            already = any(w.get("code") == "count_mismatch" for d in docs for w in d.get("match_warnings", []))
            if nb is not None and nb and nb != it["count"] and len(docs) == 1 and not already:
                warns.append({"level": "red", "code": "count_mismatch", "item": it["number"],
                              "text": f"Пункт {it['number']}: в перечне указано {it['count']} шт., приложено файлов: {nb}"})
        if it.get("sheets"):
            pages = 0
            for d in docs:
                for b in d.get("files", []):
                    rec = files.get(b["target"].split("#")[0], {})
                    if b.get("pages"):
                        pages += len(b["pages"])
                    elif rec.get("series"):
                        sid = rec["series"]["id"]
                        pages += sum(1 for r in files.values() if r.get("series", {}).get("id") == sid)
                    else:
                        pages += int(rec.get("page_count") or 0)
            if pages and pages != it["sheets"]:
                warns.append({"level": "yellow", "code": "sheets_mismatch", "item": it["number"],
                              "text": f"Пункт {it['number']}: в перечне «на {it['sheets']} л.», в файлах {pages} стр."})
    return warns


def checklist(project: dict) -> list[dict]:
    kind = project.get("doc_kind", "иск")
    try:
        cl = config.load(f"checklists/{kind}")
    except Exception:  # noqa: BLE001
        cl = {}
    if not cl:
        return []
    by_id = {d["id"]: d for d in project["registry"]}
    present_types = set()
    texts = []
    for it in project.get("items", []):
        texts.append(it.get("text", "").lower())
        for x in it.get("doc_ids", []):
            if x in by_id:
                present_types.add(by_id[x]["type_id"])
    out = []
    for c in cl.get("items", []):
        ok = bool(present_types & set(c.get("types", [])))
        if not ok and c.get("keywords"):
            ok = any(any(k in t for k in c["keywords"]) for t in texts)
        if not ok:
            out.append({"level": "info" if c.get("optional") else "yellow", "code": "checklist",
                        "text": f"Чек-лист ({cl.get('title', kind)}): нет «{c['name']}»" + (" — проверьте, требуется ли" if c.get("optional") else "")})
    return out


# --------------------------------------------------------------------------- вывод

def list_plain_text(items: list[dict], heading: str = "Приложение:") -> str:
    lines = [heading] if heading else []
    for it in items:
        lines.append(f"{it['number']}. {it['text'].rstrip('.;')};")
    if len(lines) > 1:
        lines[-1] = lines[-1].rstrip(";") + "."
    return "\n".join(lines)


def export_docx(items: list[dict], path: Path, title: str = "Приложения", font_size: int = 13) -> Path:
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"
    st.font.size = Pt(font_size)
    rpr = st.element.get_or_add_rPr()
    rfonts = rpr.find(f"{{{W_NS}}}rFonts")
    if rfonts is not None:
        rfonts.set(f"{{{W_NS}}}eastAsia", "Times New Roman")
    p = doc.add_paragraph()
    r = p.add_run(title + ":")
    r.bold = True
    for it in items:
        doc.add_paragraph(f"{it['number']}. {it['text'].rstrip('.;')};")
    if items:
        last = doc.paragraphs[-1]
        for run in last.runs:
            run.text = run.text.rstrip(";") + "."
    doc.save(str(path))
    return path


def insert_into_copy(main_doc: Path, items: list[dict], out_path: Path, list_range: tuple[int, int],
                     old_to_new: dict[int, int] | None = None) -> dict:
    """Вставка перечня в КОПИЮ основного документа вместо существующего раздела «Приложения» с сохранением стилей.
    Ссылки «(приложение № N)» в тексте с изменившимися номерами обновляются и подсвечиваются цветом.
    Возвращает {"replaced": bool, "updated_refs": [(старый, новый)], "mismatches": [...]}."""
    from .docreader import read_docx
    report = {"replaced": False, "updated_refs": [], "mismatches": []}
    dt = read_docx(main_doc)
    li, le = list_range
    zin = zipfile.ZipFile(main_doc)
    root = etree.fromstring(zin.read("word/document.xml"))
    ns = {"w": W_NS}
    body = root.find("w:body", ns)
    # абзацы тела в порядке документа (как в docreader.walk, без сносок)
    all_p = [p for p in body.iter(f"{{{W_NS}}}p")]
    nonempty = []
    for p in all_p:
        t = "".join(x.text or "" for x in p.iter(f"{{{W_NS}}}t", f"{{{W_NS}}}delText"))
        if t.strip():
            nonempty.append(p)
    body_paras = [p for p in dt.paras if not p.footnote]
    if li >= 0 and li < len(nonempty):
        head = nonempty[li]
        # удалить старые пункты
        for p in nonempty[li + 1:le]:
            p.getparent().remove(p)
        anchor = head
        tmpl_ppr = None
        if li + 1 < le and li + 1 < len(nonempty):
            ppr = nonempty[li + 1].find("w:pPr", ns)
            if ppr is not None:
                tmpl_ppr = etree.fromstring(etree.tostring(ppr))
                np_ = tmpl_ppr.find("w:numPr", ns)
                if np_ is not None:
                    tmpl_ppr.remove(np_)
        for it in items:
            p = etree.Element(f"{{{W_NS}}}p")
            anchor.addnext(p)
            if tmpl_ppr is not None:
                p.append(etree.fromstring(etree.tostring(tmpl_ppr)))
            r = etree.SubElement(p, f"{{{W_NS}}}r")
            t = etree.SubElement(r, f"{{{W_NS}}}t")
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            t.text = f"{it['number']}. {it['text'].rstrip('.;')};"
            anchor = p
        report["replaced"] = True
    else:
        # раздела нет — добавить в конец перед последним абзацем-подписью
        last = nonempty[-1] if nonempty else None
        p = etree.Element(f"{{{W_NS}}}p")
        r = etree.SubElement(p, f"{{{W_NS}}}r")
        t = etree.SubElement(r, f"{{{W_NS}}}t")
        t.text = "Приложение:"
        if last is not None:
            last.addprevious(p)
        anchor = p
        for it in items:
            q = etree.Element(f"{{{W_NS}}}p")
            r = etree.SubElement(q, f"{{{W_NS}}}r")
            t = etree.SubElement(r, f"{{{W_NS}}}t")
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            t.text = f"{it['number']}. {it['text'].rstrip('.;')};"
            anchor.addnext(q)
            anchor = q
    # обновление ссылок «(приложение № N)»
    if old_to_new:
        rx = re.compile(r"(\(\s*(?:см\.\s*)?(?:приложени[еяй]|прил\.)\s*(?:№\s*)?)(\d{1,3})")
        for tnode in root.iter(f"{{{W_NS}}}t"):
            if not tnode.text or "прил" not in tnode.text.lower():
                continue

            def rep(m):
                old = int(m.group(2))
                new = old_to_new.get(old)
                if new is not None and new != old:
                    report["updated_refs"].append((old, new))
                    return m.group(1) + str(new)
                return m.group(0)
            new_text = rx.sub(rep, tnode.text)
            if new_text != tnode.text:
                tnode.text = new_text
                run = tnode.getparent()
                rpr = run.find("w:rPr", ns)
                if rpr is None:
                    rpr = etree.Element(f"{{{W_NS}}}rPr")
                    run.insert(0, rpr)
                hl = etree.SubElement(rpr, f"{{{W_NS}}}highlight")
                hl.set(f"{{{W_NS}}}val", "yellow")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "word/document.xml":
                data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            zout.writestr(item, data)
    zin.close()
    _ = body_paras
    return report
