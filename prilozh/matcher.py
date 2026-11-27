"""Модуль В: сопоставление документов реестра и файлов — признаки и веса, пороги, объяснения,
версии, серии однотипных документов, подтверждение вручения, подсказки о связанных документах."""
from __future__ import annotations

import datetime as dt
import re

from . import config, doctypes
from .dates import iso_to_ru
from .textnorm import norm_number, numbers_fuzzy

LETTER_TYPES = {"pismo", "otvet", "uvedomlenie", "trebovanie", "pretenziya", "napominanie", "garant_pismo", "zayavlenie"}
COMPATIBLE = [LETTER_TYPES, {"dogovor", "dogovor_obesp", "specifikaciya"}, {"platezhka", "kvitanciya", "gosposhlina"},
              {"akt", "akt_sverki", "ks"}, {"spravka", "spravka_reg", "svidetelstvo"}, {"reshenie", "protokol", "prikaz"},
              {"sud_akt", "postanovlenie", "reshenie"}, {"soglasie", "soglasie_prokurora"}]


def _cfg():
    return config.load("matching")


def types_compatible(a: str, b: str) -> bool:
    if not a or not b or a == b:
        return True
    return any(a in g and b in g for g in COMPATIBLE)


def _days(a: str, b: str) -> int | None:
    try:
        return abs((dt.date.fromisoformat(a) - dt.date.fromisoformat(b)).days)
    except (TypeError, ValueError):
        return None


def _target_req(files: dict, target: str) -> tuple[dict, dict]:
    """Реквизиты кандидата: файл, сегмент файла «hash#k» или серия фото «G…»."""
    if "#" in target:
        h, k = target.split("#", 1)
        rec = files[h]
        seg = rec["segments"][int(k)]
        return seg["req"], rec
    rec = files[target]
    return rec.get("req") or {}, rec


def doc_numbers(d: dict) -> tuple[list[str], list[str]]:
    own = [n["num"] for n in d.get("numbers", []) if n["kind"] in ("own", "alt")]
    ins = [n["num"] for n in d.get("numbers", []) if n["kind"] == "in"]
    return own, ins


def score(d: dict, target: str, files: dict, bound_elsewhere: dict[str, str], amounts: list[str]) -> dict:
    W = _cfg()["weights"]
    NN = _cfg()["no_number"]
    req, rec = _target_req(files, target)
    own, ins = doc_numbers(d)
    f_nums = req.get("numbers", [])
    f_in = req.get("in_numbers", [])
    f_type = req.get("type_id", "")
    f_date = req.get("date", "")
    expl: list[str] = []
    conflicts: list[dict] = []
    s = 0.0
    strong_number = False
    no_req = d.get("flags", {}).get("no_requisites")
    if own:
        best = 2
        for a in own:
            for b in f_nums:
                best = min(best, numbers_fuzzy(a, b))
        if best == 0:
            s += W["number_header_exact"]
            strong_number = True
            expl.append(f"номер № {own[0]} в шапке")
        elif best == 1:
            s += W["number_fuzzy"]
            expl.append(f"номер похож (возможна ошибка распознавания): {f_nums[0]}")
        else:
            mentioned = set(req.get("mentioned", []))
            if any(norm_number(a) in mentioned for a in own):
                s += W["number_in_body_only"]
                expl.append("номер есть только в тексте (файл ссылается на документ)")
            if f_nums and types_compatible(d["type_id"], f_type):
                s += W["number_conflict"]
                expl.append(f"у файла другой номер: № {f_nums[0]}")
        if ins and f_in and any(numbers_fuzzy(a, b) == 0 for a in ins for b in f_in):
            s += W["in_number"]
            expl.append("совпал входящий номер")
    # вид
    if f_type:
        if f_type == d["type_id"] or types_compatible(d["type_id"], f_type):
            s += NN["type_match"] if not own else W["type_match"]
            expl.append(f"вид: {doctypes.by_id(f_type).name.lower()}")
        else:
            s += W["type_conflict"]
            expl.append(f"другой вид: {doctypes.by_id(f_type).name.lower()}")
    # дата
    date_ok = False
    if d.get("date"):
        if f_date and f_date == d["date"]:
            s += NN["date_exact"] if not own else W["date_exact"]
            date_ok = True
            expl.append(f"дата {iso_to_ru(f_date)}")
        elif f_date and f_date != d["date"]:
            s += W["date_conflict"]
            expl.append(f"в файле другая дата: {iso_to_ru(f_date)}")
            if strong_number:
                conflicts.append({"code": "date_mismatch", "level": "red",
                                  "text": f"Проверьте дату: в тексте «{iso_to_ru(d['date'])}», в файле «{iso_to_ru(f_date)}»"})
        elif d["date"] in req.get("mentioned_dates", []):
            s += W["date_in_body"]
        if not f_date and (rec.get("scan") or rec.get("kind") in ("jpg", "png", "tiff", "heic")) and strong_number:
            conflicts.append({"code": "date_unread", "level": "yellow",
                              "text": f"Дата в файле не распознана (возможно, рукописная) — сверьте с «{iso_to_ru(d['date'])}»"})
        fd = (rec.get("meta", {}) or {}).get("exif_date")
        if fd and (_days(fd, d["date"]) or 999) <= 3:
            s += W["file_date_close"]
            expl.append("дата съёмки близка")
    # номер в файле есть, а в тексте его нет (у документа реквизиты неполные)
    if not own and f_nums and strong_number is False and d.get("date") and date_ok and types_compatible(d["type_id"], f_type):
        expl.append(f"номер файла № {f_nums[0]} (в тексте номер не указан)")
    # автор
    if d.get("author") and req.get("author"):
        if d["author"] == req["author"]:
            s += NN["author_match"] if not own else W["author_match"]
            expl.append(f"автор: {req['author']}")
        elif d["type_id"] not in ("dogovor", "dop_soglashenie", "dogovor_obesp", "akt_sverki", "specifikaciya", "grafik"):
            s += W["author_conflict"]
            expl.append(f"другой автор: {req['author']}")
    # суммы
    if amounts and req.get("amounts"):
        if set(amounts) & set(req["amounts"]):
            s += W["amount_match"]
            expl.append("совпала сумма")
    # ключевые слова: квалификатор («осмотра», «займа», «о возврате»)
    qual_title = False
    q = (d.get("qualifier") or "").lower()
    qwords = [w[:6] for w in re.findall(r"[а-яёәғқңөұүһі]{5,}", q) if w not in ("истца", "ответчика")]
    if qwords:
        kw = set(req.get("kw", []))
        hit = [w for w in qwords if w in kw]
        title = (req.get("title") or "").lower()
        if any(w in title for w in qwords) and not own:
            s += NN["qualifier_in_title"]
            expl.append("ключевое слово в заголовке")
            qual_title = True
        elif hit:
            s += NN["keywords"] if no_req else W["keywords"]
            expl.append("ключевые слова: " + ", ".join(hit[:3]))
    # подсказки в имени файла
    hints = req.get("hints", {})
    if own and any(norm_number(a) in hints.get("name_numbers", []) or norm_number(a).replace("/", "-") in hints.get("name_numbers", []) for a in own):
        s += W["name_hint"]
        expl.append("номер в имени файла")
    elif hints.get("name_type") and hints["name_type"] == d["type_id"] and not f_type:
        s += W["name_hint"] / 2
    if target in bound_elsewhere and bound_elsewhere[target] != d["id"]:
        s += W["already_bound"]
        expl.append(f"файл уже привязан к {bound_elsewhere[target]}")
    conf = max(0.0, min(100.0, s))
    if no_req:
        conf = min(conf, NN["max_without_requisites"])
    return {"target": target, "conf": round(conf), "explain": expl, "conflicts": conflicts,
            "strong_number": strong_number, "date_ok": date_ok, "qual_title": qual_title}


def _kind_rank(rec: dict) -> int:
    pref = _cfg().get("version_preference", ["signed", "scan", "pdf", "image", "docx", "other"])
    if rec.get("signed"):
        k = "signed"
    elif rec.get("scan"):
        k = "scan"
    elif rec.get("kind") == "pdf":
        k = "pdf"
    elif rec.get("kind") in ("jpg", "png", "tiff", "heic", "bmp", "webp", "gif"):
        k = "image"
    elif rec.get("kind") in ("docx", "doc", "rtf", "odt"):
        k = "docx"
    else:
        k = "other"
    return pref.index(k) if k in pref else len(pref)


def _same_document(a: dict, b: dict) -> bool:
    ra, rb = a.get("req", {}), b.get("req", {})
    if not ra.get("numbers") or not rb.get("numbers"):
        return False
    return (numbers_fuzzy(ra["numbers"][0], rb["numbers"][0]) == 0 and
            (not ra.get("date") or not rb.get("date") or ra["date"] == rb["date"]) and
            types_compatible(ra.get("type_id", ""), rb.get("type_id", "")))


def candidate_targets(files: dict) -> list[str]:
    out = []
    for h, rec in files.items():
        if rec.get("status") not in ("ok",) or rec.get("never"):
            continue
        if rec.get("kind") in ("sig", "zip", "7z", "rar", "lnk", "empty", "corrupt", "error", "unreadable"):
            continue
        if rec.get("series") and not rec.get("series_lead"):
            continue
        if rec.get("segments"):
            for k in range(len(rec["segments"])):
                out.append(f"{h}#{k}")
        out.append(h)
    return out


def match_all(project: dict, only_unconfirmed: bool = True) -> None:
    """Пересчитать кандидатов и автопринятие для всех документов реестра. Решения юриста сохраняются."""
    cfg = _cfg()
    th = dict(cfg["thresholds"])
    th.update(project.get("settings", {}).get("thresholds", {}) or {})
    manual_only = project.get("settings", {}).get("manual_only", th.get("manual_only", False))
    files = project["files"]
    registry = project["registry"]
    rejected = {tuple(x) for x in project.get("rejected_pairs", [])}
    targets = candidate_targets(files)
    bound: dict[str, str] = {}
    for d in registry:
        for b in d.get("files", []):
            if b.get("state") in ("confirmed", "manual"):
                bound[b["target"]] = d["id"]
    # суммы из контекста иска (для платёжек и справок)
    for d in registry:
        if d["status"] in ("excluded", "absent"):
            d["candidates"] = []
            continue
        has_decision = any(b.get("state") in ("confirmed", "manual") for b in d.get("files", []))
        if only_unconfirmed and has_decision:
            d["match"] = "confirmed"
            continue
        amounts = []
        for m in d.get("mentions", []):
            for a in re.findall(r"(\d{1,3}(?:[  ]\d{3})+|\d{5,})(?:[.,]\d{2})?\s*(?:тенге|тг|₸|KZT)", m.get("sentence", "")):
                amounts.append(re.sub(r"\s", "", a))
        scored = []
        for t in targets:
            if (d["id"], t) in rejected or (d["id"], t.split("#")[0]) in rejected:
                continue
            sc = score(d, t, files, bound, amounts)
            if sc["conf"] >= 25:
                scored.append(sc)
        # сегмент лучше всего файла, если номер совпал в сегменте
        seg_good = {sc["target"].split("#")[0] for sc in scored if "#" in sc["target"] and sc["conf"] >= th["yellow"]}
        scored = [sc for sc in scored if not ("#" not in sc["target"] and sc["target"] in seg_good)]
        scored.sort(key=lambda x: (-x["conf"], "#" not in x["target"]))
        # версии одного документа (Word и скан, проект и подписанный)
        top = scored[:8]
        versions = []
        if len(top) >= 2 and top[0]["conf"] >= th["yellow"]:
            r0 = _target_req(files, top[0]["target"])[1]
            for c in top[1:]:
                rc = _target_req(files, c["target"])[1]
                if c["conf"] >= top[0]["conf"] - 20 and rc is not r0 and _same_document(r0, rc) and "#" not in c["target"]:
                    versions.append(c)
        d["candidates"] = top
        d["versions"] = []
        d["match_warnings"] = []
        if not top:
            d["files"] = [b for b in d.get("files", []) if b.get("state") in ("confirmed", "manual")]
            d["match"] = "none"
            continue
        best = top[0]
        if versions:
            group = [best] + versions
            group.sort(key=lambda c: (_kind_rank(_target_req(files, c["target"])[1]), -_target_req(files, c["target"])[1].get("mtime", 0)))
            pref = group[0]
            d["versions"] = [c["target"] for c in group]
            pref = dict(pref)
            pref["explain"] = pref["explain"] + [f"выбрана версия: {_version_label(_target_req(files, pref['target'])[1])}; всего версий: {len(group)}"]
            d["files"] = [{"target": pref["target"], "state": "proposed", "conf": pref["conf"], "explain": pref["explain"]}]
            d["match"] = "yellow"
            d["match_warnings"].append({"code": "versions", "level": "yellow",
                                        "text": f"Найдено {len(group)} версии документа — выбрана {_version_label(_target_req(files, pref['target'])[1])}, подтвердите"})
            for c in group:
                d["match_warnings"].extend(c["conflicts"])
            continue
        second = top[1]["conf"] if len(top) > 1 else 0
        tie = len(top) > 1 and best["conf"] - second < 5 and best["conf"] >= th["yellow"]
        green = (not manual_only and best["conf"] >= th["green"] and best["conf"] - second >= th["margin"]
                 and not best["conflicts"] and not d.get("flags", {}).get("no_requisites")
                 and (best["strong_number"] or (best["date_ok"] and best.get("qual_title") and not doc_numbers(d)[0])))
        if tie:
            d["files"] = []
            d["match"] = "red"
            d["match_warnings"].append({"code": "tie", "level": "yellow", "text": "Два файла с равной уверенностью — выберите вручную"})
        elif green:
            d["files"] = [{"target": best["target"], "state": "auto", "conf": best["conf"], "explain": best["explain"]}]
            d["match"] = "green"
        elif best["conf"] >= th["yellow"]:
            d["files"] = [{"target": best["target"], "state": "proposed", "conf": best["conf"], "explain": best["explain"]}]
            d["match"] = "yellow"
        else:
            d["files"] = []
            d["match"] = "red"
        d["match_warnings"].extend(best["conflicts"])
        if d["files"] and "#" in d["files"][0]["target"]:
            h, k = d["files"][0]["target"].split("#")
            d["files"][0]["pages"] = files[h]["segments"][int(k)]["pages"]
    _series(project)
    _delivery_and_related(project)
    for d in registry:
        if d["status"] not in ("excluded", "absent") and not d.get("files") and d.get("match") != "confirmed":
            d.setdefault("match_warnings", []).append({"code": "no_file", "level": "red", "text": "Файл не найден"})


def _version_label(rec: dict) -> str:
    if rec.get("signed"):
        return "подписанная ЭЦП"
    if rec.get("scan"):
        return "скан"
    return {"pdf": "PDF", "docx": "Word", "doc": "Word"}.get(rec.get("kind"), rec.get("kind", "файл"))


def _series(project: dict) -> None:
    """Пункты-серии без реквизитов: «Платёжные поручения о возврате займа (6 шт.)», «Фотоматериалы (4 фото)»."""
    files = project["files"]
    registry = project["registry"]
    items = {str(it["number"]): it for it in project.get("items", [])}
    used = {b["target"].split("#")[0] for d in registry for b in d.get("files", [])}
    for d in registry:
        if not d.get("flags", {}).get("no_requisites") or d["status"] in ("excluded", "absent"):
            continue
        if any(b.get("state") in ("confirmed", "manual") for b in d.get("files", [])):
            continue
        it = next((items[x] for x in d.get("list_items", []) if x in items), None)
        expected = (it or {}).get("count")
        tdef = doctypes.by_id(d["type_id"])
        plural = bool(re.search(r"(?:ия|ии|ы|и)\b", (d.get("qualifier") or "").split(" ")[0] if d.get("qualifier") else ""))
        if not expected and not plural:
            continue
        if d["type_id"] == "foto":
            pool = [h for h, r in files.items() if r.get("kind") in ("jpg", "png", "heic", "tiff", "bmp", "webp")
                    and not (r.get("req") or {}).get("type_id") and h not in used and not r.get("series") and not r.get("never")]
            # фото из одной папки
            by_dir: dict[str, list[str]] = {}
            for h in pool:
                by_dir.setdefault(files[h]["paths"][0].rsplit("/", 1)[0].rsplit("\\", 1)[0], []).append(h)
            group = max(by_dir.values(), key=len) if by_dir else []
        else:
            q = (d.get("qualifier") or "").lower()
            qwords = [w[:6] for w in re.findall(r"[а-яёәғқңөұүһі]{5,}", q) if not tdef.name.lower().startswith(w[:5])]
            group = []
            for h, r in files.items():
                req = r.get("req") or {}
                if h in used or r.get("never") or not types_compatible(req.get("type_id", ""), d["type_id"]) or not req.get("type_id"):
                    continue
                kw = set(req.get("kw", []))
                if qwords and not any(w in kw for w in qwords):
                    continue
                group.append(h)
        if not group:
            continue
        group.sort(key=lambda h: ((files[h].get("req") or {}).get("date", ""), files[h]["name"]))
        d["files"] = [{"target": h, "state": "proposed", "conf": 70, "explain": ["серия однотипных документов"]} for h in group]
        d["match"] = "yellow"
        d["match_warnings"] = []
        if expected and expected != len(group):
            d["match_warnings"].append({"code": "count_mismatch", "level": "red",
                                        "text": f"В перечне указано {expected} шт., найдено {len(group)}"})
        used.update(group)


def _delivery_and_related(project: dict) -> None:
    files = project["files"]
    registry = project["registry"]
    used = {b["target"].split("#")[0] for d in registry for b in d.get("files", [])}
    for d in registry:
        own, _ = doc_numbers(d)
        if not own or d["type_id"] not in LETTER_TYPES:
            continue
        keys = {norm_number(x) for x in own}
        sugg = []
        for h, r in files.items():
            req = r.get("req") or {}
            if h in used:
                continue
            if req.get("type_id") in ("pochta",) or (r.get("kind") in ("eml", "msg") and keys & set(req.get("mentioned", []))):
                if keys & set(req.get("mentioned", [])) or keys & {norm_number(x) for x in req.get("numbers", [])}:
                    sugg.append(h)
        d["delivery"] = sugg
    # связанные документы: в иске ДС № 1 и № 3, а в папке есть ДС № 2
    reg_by_type: dict[str, set[str]] = {}
    for d in registry:
        own, _ = doc_numbers(d)
        for n in own:
            reg_by_type.setdefault(d["type_id"], set()).add(norm_number(n))
    hints = []
    for h, r in files.items():
        if h in used:
            continue
        req = r.get("req") or {}
        t = req.get("type_id")
        if t in ("dop_soglashenie", "pretenziya", "specifikaciya") and req.get("numbers"):
            n = norm_number(req["numbers"][0])
            known = reg_by_type.get(t, set())
            if n not in known and n.isdigit() and any(k.isdigit() and abs(int(k) - int(n)) == 1 for k in known):
                hints.append({"file": h, "text": f"В папке есть {doctypes.by_id(t).name.lower()} № {req['numbers'][0]}, а в тексте оно не упомянуто"})
    project["related_hints"] = hints


def unbound_files(project: dict) -> list[str]:
    used = {b["target"].split("#")[0] for d in project["registry"] for b in d.get("files", [])}
    series_used = set()
    for h in used:
        s = project["files"].get(h, {}).get("series")
        if s:
            series_used.update(x for x, r in project["files"].items() if r.get("series", {}).get("id") == s["id"])
    out = []
    for h, r in project["files"].items():
        if h in used or h in series_used or r.get("kind") == "sig":
            continue
        out.append(h)
    return out
