"""Проект (раздел 11): состояние работы, сохранение (атомарно, с резервными копиями), перенос путей,
повторный анализ с отчётом об изменениях, журнал решений."""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import shutil
from pathlib import Path

from . import PROJECT_SUFFIX, VERSION
from .paths import lp, lpp

BACKUPS = 10

DEFAULT_SETTINGS = {
    "list_mode": "existing",          # existing | compose
    "order": "mention",               # mention | chrono | groups | manual
    "name_template": "{Пункт}-{Порядковый}_{Вид}_№{Номер}_от_{Дата}",
    "folder_template": "{Пункт}_{Короткое}",
    "package_template": "Приложения_к_{ВидДок}_{Ответчик}_{Дата}",
    "subfolders": True,
    "one_pdf_per_item": False,
    "one_pdf_volume": False,
    "spaces_to_underscore": True,
    "translit": False,
    "images_to_pdf": True,
    "photos_as_is": False,
    "office_to_pdf": True,
    "autocontrast": False,
    "crop_sheet": False,
    "compress": "none",               # none | lossless | standard | strong
    "stamp": False,
    "page_numbers": False,
    "ocr_layer": False,
    "clean_metadata": True,
    "limits_profile": "Судебный кабинет",
    "include_report_in_zip": False,
    "keep_versions": True,
    "ocr_mode": "fast",
    "manual_only": False,
    "ai_forbidden": False,
    "signature_check": False,
    "aes_password": "",
    "thresholds": {},
}


def now() -> str:
    return dt.datetime.now().replace(microsecond=0).isoformat(sep=" ")


def new_project(name: str = "") -> dict:
    return {
        "format": "prilozheniya-project", "app_version": VERSION, "name": name or "Новый проект",
        "created": now(), "modified": now(), "doc_kind": "иск",
        "main_doc": {}, "sources": [], "extra_files": [], "output_dir": "",
        "parties": [], "settings": copy.deepcopy(DEFAULT_SETTINGS),
        "registry": [], "items": [], "files": {}, "skipped": [],
        "analysis": {}, "rejected_pairs": [], "never_attach": [], "accepted_warnings": [],
        "history": [], "builds": [], "related_hints": [], "passwords": [], "confidential": False,
    }


def log_decision(project: dict, action: str, details: str) -> None:
    project.setdefault("history", []).append({"time": now(), "action": action, "details": details})
    if len(project["history"]) > 5000:
        project["history"] = project["history"][-5000:]


def project_path_for(project: dict) -> Path | None:
    p = project.get("_path")
    return Path(p) if p else None


def default_project_path(project: dict) -> Path:
    out = project.get("output_dir") or str(Path.home())
    name = re.sub(r'[\\/:*?"<>|]', "_", project.get("name") or "Проект")[:60]
    return Path(out) / f"{name}{PROJECT_SUFFIX}"


def cache_dir_for(path: Path) -> Path:
    return path.with_name(path.name.replace(PROJECT_SUFFIX, "") + "_служебное") / "кэш"


def service_dir_for(path: Path) -> Path:
    return path.with_name(path.name.replace(PROJECT_SUFFIX, "") + "_служебное")


def _rel(p: str, base: Path) -> str:
    try:
        return os.path.relpath(p, base)
    except ValueError:
        return ""


def save(project: dict, path: Path | None = None) -> Path:
    """Атомарная запись: временный файл → os.replace; последние 10 версий — в папке резервных копий."""
    path = Path(path or project.get("_path") or default_project_path(project))
    lpp(path.parent, 60).mkdir(parents=True, exist_ok=True)
    project["_path"] = str(path)
    project["modified"] = now()
    base = path.parent
    data = {k: v for k, v in project.items() if not k.startswith("_")}
    # относительные пути — для переноса на другой ПК / смены буквы флешки
    data["main_doc"] = dict(data.get("main_doc") or {})
    if data["main_doc"].get("path"):
        data["main_doc"]["rel"] = _rel(data["main_doc"]["path"], base)
    data["sources"] = [{"path": s["path"], "rel": _rel(s["path"], base)} if isinstance(s, dict) else {"path": s, "rel": _rel(s, base)}
                       for s in data.get("sources", [])]
    data["output_dir_rel"] = _rel(data.get("output_dir", ""), base) if data.get("output_dir") else ""
    data.pop("aes_password", None)
    if data.get("settings", {}).get("aes_password"):
        data["settings"] = dict(data["settings"])
        data["settings"]["aes_password"] = ""
    data.pop("passwords", None)
    text = json.dumps(data, ensure_ascii=False, indent=1)
    tmp = path.with_name(path.name + ".tmp")
    with open(lp(tmp), "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    if lpp(path).exists():
        bdir = lpp(service_dir_for(path) / "резервные_копии", 60)
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        try:
            shutil.copy2(lp(path), lp(bdir / f"{path.stem}_{stamp}.json"))
        except OSError:
            pass
        olds = sorted(bdir.glob("*.json"))
        for o in olds[:-BACKUPS]:
            try:
                o.unlink()
            except OSError:
                pass
    os.replace(lp(tmp), lp(path))
    return path


def load(path: Path) -> dict:
    path = Path(path)
    data = json.loads(Path(lp(path)).read_text(encoding="utf-8"))
    if data.get("format") != "prilozheniya-project":
        raise ValueError("Это не файл проекта «Приложения к иску»")
    proj = new_project()
    proj.update(data)
    settings = copy.deepcopy(DEFAULT_SETTINGS)
    settings.update(data.get("settings") or {})
    proj["settings"] = settings
    proj["_path"] = str(path)
    base = path.parent
    # пути: абсолютный → относительный от папки проекта
    md = proj.get("main_doc") or {}
    if md.get("path") and not os.path.exists(lp(md["path"])) and md.get("rel"):
        cand = os.path.normpath(os.path.join(base, md["rel"]))
        if os.path.exists(lp(cand)):
            md["path"] = cand
    srcs = []
    for s in proj.get("sources", []):
        p = s["path"] if isinstance(s, dict) else s
        if not os.path.exists(lp(p)) and isinstance(s, dict) and s.get("rel"):
            cand = os.path.normpath(os.path.join(base, s["rel"]))
            if os.path.exists(lp(cand)):
                p = cand
        srcs.append(p)
    proj["sources"] = srcs
    if proj.get("output_dir") and not os.path.isdir(lp(proj["output_dir"])) and data.get("output_dir_rel"):
        cand = os.path.normpath(os.path.join(base, data["output_dir_rel"]))
        if os.path.isdir(lp(cand)):
            proj["output_dir"] = cand
    return proj


def missing_paths(project: dict) -> list[str]:
    out = []
    md = (project.get("main_doc") or {}).get("path")
    if md and not os.path.exists(lp(md)):
        out.append(md)
    for s in project.get("sources", []):
        if not os.path.exists(lp(s)):
            out.append(s)
    return out


def relink_files(project: dict, new_files: dict) -> dict:
    """После смены места папки: перепривязка по хэшу, а не по имени. Возвращает отчёт."""
    old = project.get("files", {})
    report = {"relinked": 0, "missing": [], "new": []}
    for h, rec in new_files.items():
        if h in old:
            for k in ("never", "never_user", "manual_pages", "do_not_modify", "order"):
                if k in old[h]:
                    rec[k] = old[h][k]
            if old[h].get("paths") != rec.get("paths"):
                report["relinked"] += 1
        else:
            report["new"].append(h)
    for h in old:
        if h not in new_files:
            report["missing"].append(h)
    return report


def rescan_diff(project: dict, new_files: dict) -> dict:
    """Пересканирование: новые, изменённые и удалённые файлы; привязанные изменённые/удалённые → красное предупреждение."""
    old = project.get("files", {})
    old_by_path = {os.path.normcase(p): h for h, r in old.items() for p in r.get("paths", [])}
    new_by_path = {os.path.normcase(p): h for h, r in new_files.items() for p in r.get("paths", [])}
    added = [p for p in new_by_path if p not in old_by_path]
    removed = [p for p in old_by_path if p not in new_by_path]
    changed = [p for p in new_by_path if p in old_by_path and new_by_path[p] != old_by_path[p]]
    bound = {b["target"].split("#")[0]: d for d in project["registry"] for b in d.get("files", [])}
    alerts = []
    for p in changed:
        h_old = old_by_path[p]
        if h_old in bound:
            d = bound[h_old]
            alerts.append({"level": "red", "code": "file_changed", "doc": d["id"],
                           "text": f"Файл изменён после привязки, проверьте: {os.path.basename(p)} ({d['title']})"})
            # перенести привязку на новую версию с понижением до «предложено»
            for b in d["files"]:
                if b["target"].split("#")[0] == h_old:
                    b["target"] = new_by_path[p]
                    b["state"] = "proposed"
    for p in removed:
        h_old = old_by_path[p]
        if h_old in bound and h_old not in new_files:
            d = bound[h_old]
            alerts.append({"level": "red", "code": "file_removed", "doc": d["id"],
                           "text": f"Привязанный файл удалён или недоступен: {os.path.basename(p)} ({d['title']})"})
    return {"added": added, "removed": removed, "changed": changed, "alerts": alerts}


def merge_analysis(project: dict, an, keep_decisions: bool = True) -> dict:
    """Применить результат анализа основного документа к проекту, сохранив решения юриста по неизменившимся документам.
    Возвращает отчёт об изменениях (новая редакция иска)."""
    from .analyzer import doc_title
    old = {(_doc_key(d)): d for d in project.get("registry", [])}
    report = {"new": [], "gone": [], "changed": [], "items_shift": []}
    new_reg = []
    for d in an.registry:
        k = _doc_key(d)
        o = old.pop(k, None)
        if o is None:
            # поиск по номеру с изменившейся датой
            o = next((x for kk, x in list(old.items()) if kk[1] and kk[1] == k[1] and kk[0] == k[0]), None)
            if o is not None:
                old.pop(_doc_key(o), None)
                report["changed"].append(f"{o['title']} → {d['title']}")
        if o is not None and keep_decisions:
            for fld in ("status", "files", "summary", "summary_manual", "manual_title", "type_override", "note", "never_files"):
                if fld in o:
                    if fld == "summary" and not o.get("summary_manual"):
                        continue
                    d[fld] = o[fld]
            d["id"] = o["id"] if not any(x["id"] == o["id"] for x in new_reg) else d["id"]
        elif o is None and project.get("registry"):
            report["new"].append(d["title"])
        new_reg.append(d)
    for o in old.values():
        if o.get("source") in ("manual", "folder"):
            new_reg.append(o)
        else:
            report["gone"].append(o["title"])
    # уникальные id
    seen = set()
    n = 1
    for d in new_reg:
        while d["id"] in seen:
            d["id"] = f"D{n:03d}"
            n += 1
        seen.add(d["id"])
        d["title"] = d.get("manual_title") or doc_title(d)
    # пункты перечня: сохранить ручные формулировки
    old_items = {str(it.get("number")): it for it in project.get("items", [])}
    items = []
    id_map = {}
    for d_new in an.registry:
        id_map[d_new.get("_orig_id", d_new["id"])] = d_new["id"]
    for it in an.items:
        it = dict(it)
        o = old_items.get(str(it["number"]))
        if o and o.get("text_manual"):
            it["text"] = o["text"]
            it["text_manual"] = True
        if o and o.get("short_manual"):
            it["short"] = o["short"]
            it["short_manual"] = True
        if o and o.get("text") != it["text"] and not o.get("text_manual"):
            report["items_shift"].append(f"Пункт {it['number']}: «{o.get('text', '')[:60]}» → «{it['text'][:60]}»")
        items.append(it)
    project["registry"] = new_reg
    if project["settings"].get("list_mode") == "existing" or not project.get("items"):
        project["items"] = items
    project["analysis"] = {
        "paras": an.paras, "struck": an.struck, "excluded": an.excluded, "checks": an.checks,
        "list_found": an.list_found, "list_para_range": list(an.list_para_range), "main_date": an.main_date,
        "doc_warnings": an.doc_warnings, "aliases": an.aliases,
    }
    if not project.get("parties"):
        project["parties"] = an.parties
    return report


def _doc_key(d: dict) -> tuple:
    from .textnorm import norm_number
    own = sorted(norm_number(n["num"]) for n in d.get("numbers", []) if n["kind"] in ("own", "alt"))
    return (d.get("type_id"), own[0] if own else "", d.get("date", "") if not own else d.get("date", "")[:4],
            "" if own or d.get("date") else (d.get("qualifier") or "")[:40])


def delete_service_data(path: Path) -> None:
    shutil.rmtree(lpp(service_dir_for(Path(path))), ignore_errors=True)
