"""Модуль Д: формирование пакета (раздел 8) — план, преобразования копий, лимиты, архив UTF-8 с контрольной
распаковкой, опись (DOCX + PDF), отчёт проверки с SHA-256, версии пакета."""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import os
import re
import shutil
import threading
import zipfile
import zlib
from pathlib import Path

from . import config, doctypes, extract, pdftools
from .dates import iso_to_ru
from .indexer import full_sha256
from .listing import ensure_short_names, sanitize_component
from .naming import doc_values, fit_length, pad, render, unique
from .paths import disp, lp, lpp, new_temp

MAX_NAME = 100
MAX_PATH = 240


class BuildError(Exception):
    pass


def limits(project: dict) -> dict:
    cfg = config.load("limits")
    name = project["settings"].get("limits_profile") or cfg.get("default")
    prof = (cfg.get("profiles") or {}).get(name) or {}
    custom = project["settings"].get("limits_custom") or {}
    prof = {**prof, **custom}
    return {"name": name, "file": int(float(prof.get("max_file_mb", 0)) * 1024 * 1024),
            "archive": int(float(prof.get("max_archive_mb", 0)) * 1024 * 1024),
            "count": int(prof.get("max_files", 0) or 0), "formats": [f.lower() for f in prof.get("formats", []) or []]}


def _defendant(project: dict) -> str:
    for p in project.get("parties", []):
        if p.get("role") == "Ответчик":
            syn = [s for s in p.get("synonyms", []) if s not in ("Ответчик",)]
            return syn[0] if syn else re.sub(r"^(?:ТОО|АО|ИП)\s*", "", p.get("name", "")).strip("«»\" ")
    return ""


def package_name(project: dict) -> str:
    kind = project.get("doc_kind", "иск")
    kind_gen = {"иск": "иску", "отзыв": "отзыву", "возражение": "возражению", "апелляционная жалоба": "апелляционной_жалобе",
                "жалоба": "жалобе", "заявление": "заявлению", "ходатайство": "ходатайству", "служебная записка": "служебной_записке",
                "заявление об обеспечении": "заявлению"}.get(kind, kind)
    vals = {"ВидДок": kind_gen, "Ответчик": _defendant(project), "Дата": dt.date.today().strftime("%d.%m.%Y")}
    tpl = project["settings"].get("package_template") or "Приложения_к_{ВидДок}_{Ответчик}_{Дата}"
    return render(tpl, vals, project["settings"].get("spaces_to_underscore", True), project["settings"].get("translit", False))


def _target_sources(project: dict, target: str) -> tuple[list[str], list[int] | None, dict]:
    files = project["files"]
    h = target.split("#")[0]
    rec = files.get(h)
    if rec is None:
        return [], None, {}
    pages = None
    if "#" in target:
        k = int(target.split("#")[1])
        pages = rec["segments"][k]["pages"] if k < len(rec.get("segments", [])) else None
    if rec.get("series"):
        sid = rec["series"]["id"]
        members = sorted([r for r in files.values() if r.get("series", {}).get("id") == sid], key=lambda r: r["series"]["pos"])
        custom = rec.get("order")
        if custom:
            members = sorted(members, key=lambda r: custom.index(r["hash"]) if r["hash"] in custom else 999)
        return [m["paths"][0] for m in members], None, rec
    return [rec["paths"][0]], pages, rec


def sig_companions(rec: dict, files: dict) -> list[str]:
    """Файлы ЭЦП (.cms/.sig/.p7s) с тем же именем, что и подписанный файл."""
    out = []
    base_paths = {os.path.normcase(p) for p in rec.get("paths", [])}
    for r in files.values():
        if r.get("kind") != "sig":
            continue
        for p in r.get("paths", []):
            stem, ext = os.path.splitext(p)
            if ext.lower() in extract.SIG_EXT and (os.path.normcase(stem) in base_paths or
                                                     any(os.path.normcase(os.path.splitext(bp)[0]) == os.path.normcase(stem) for bp in base_paths)):
                out.append(p)
    return out


def plan(project: dict) -> dict:
    """План пакета: папки, имена, преобразования, оценка размера. Ничего не записывает."""
    st = project["settings"]
    ensure_short_names(project)
    by_id = {d["id"]: d for d in project["registry"]}
    files = project["files"]
    items = project.get("items", [])
    total_items = max([int(it["number"]) for it in items if str(it["number"]).isdigit()] + [len(items)])
    pname = package_name(project)
    out_root_len = len(os.path.join(project.get("output_dir", ""), pname)) + 1
    result = {"package_name": pname, "items": [], "warnings": [], "est_size": 0, "files_count": 0}
    lim = limits(project)
    used_top: set[str] = set()
    sp, tr = st.get("spaces_to_underscore", True), st.get("translit", False)
    for idx, it in enumerate(items, 1):
        num = str(it["number"])
        nnum = int(num) if num.isdigit() else idx
        item_no = pad(nnum, total_items)
        short = it.get("short") or "Пункт"
        folder = render(st.get("folder_template") or "{Пункт}_{Короткое}", {"Пункт": item_no, "Короткое": short}, sp, tr)
        folder = fit_length(folder, "", 60, MAX_PATH - out_root_len - 60)
        pi = {"number": num, "item_no": item_no, "folder": folder if st.get("subfolders", True) else "", "text": it["text"],
              "files": [], "warnings": [], "doc_ids": list(it.get("doc_ids", []))}
        used: set[str] = used_top if not st.get("subfolders", True) else set()
        entries = []
        for did in it.get("doc_ids", []):
            d = by_id.get(did)
            if not d or d["status"] in ("excluded",):
                continue
            bindings = [b for b in d.get("files", []) if b.get("state") in ("auto", "confirmed", "manual", "proposed")]
            if not bindings:
                pi["warnings"].append({"level": "red", "code": "no_file", "text": f"Файл не найден: {d['title']}"})
            for b in bindings:
                entries.append((d, b))
            for h in d.get("attach_delivery", []):
                entries.append((d, {"target": h, "state": "manual", "delivery": True}))
        for h in it.get("extra_files", []):
            entries.append((None, {"target": h, "state": "manual"}))
        seq_total = len(entries)
        unconf_seen: set[str] = set()
        for k, (d, b) in enumerate(entries, 1):
            sources, pages, rec = _target_sources(project, b["target"])
            if not sources:
                pi["warnings"].append({"level": "red", "code": "no_source", "text": "Файл не найден в папке (удалён или недоступен)"})
                continue
            if pages is None and b.get("pages"):
                pages = b["pages"]
            kind = rec.get("kind", "")
            signed = bool(rec.get("signed")) or bool(sig_companions(rec, files))
            do_not_modify = signed or bool(rec.get("do_not_modify"))
            ops: list[str] = []
            ext = os.path.splitext(sources[0])[1].lower() or ".bin"
            if kind == "pdf":
                ext = ".pdf"
            is_photo_item = d is not None and d["type_id"] in ("foto",)
            if kind in extract.IMAGE_KINDS:
                if st.get("images_to_pdf", True) and not (is_photo_item and st.get("photos_as_is")):
                    ops.append("images_to_pdf")
                    ext = ".pdf"
                elif kind == "heic":
                    ops.append("heic_to_jpg")
                    ext = ".jpg"
            elif kind in ("docx", "doc", "rtf", "odt") and st.get("office_to_pdf", True) and not do_not_modify:
                ops.append("office_to_pdf")
                ext = ".pdf"
            elif kind in ("xlsx", "xls", "ods") and st.get("office_to_pdf", True) and st.get("excel_to_pdf", False) and not do_not_modify:
                ops.append("office_to_pdf")
                ext = ".pdf"
            elif kind in ("eml", "msg"):
                ops.append("email_to_pdf")
                ext = ".pdf"
            elif kind == "txt" and st.get("txt_to_pdf", False):
                ops.append("text_to_pdf")
                ext = ".pdf"
            if pages is not None and kind == "pdf":
                if signed:
                    pi["warnings"].append({"level": "yellow", "code": "signed_segment",
                                           "text": "Подписанный файл нельзя разрезать без потери подписи — приложен целиком"})
                    pages = None
                else:
                    ops.insert(0, "extract_pages")
            if ext == ".pdf" and not do_not_modify:
                if st.get("compress", "none") != "none":
                    ops.append("compress")
                if st.get("ocr_layer") and rec.get("scan"):
                    ops.append("ocr_layer")
                if st.get("clean_metadata", True):
                    ops.append("clean_meta")
            if ext == ".docx" and st.get("clean_metadata", True) and not do_not_modify:
                ops.append("clean_docx_meta")
            seq = str(k) if seq_total < 10 else str(k).zfill(2)
            vals = doc_values(d, item_no, seq, short)
            if d is None:
                vals["Вид"] = os.path.splitext(rec.get("name", "файл"))[0][:40]
            elif d.get("flags", {}).get("no_requisites"):
                freq = rec.get("req") or {}
                if freq.get("type_id") and (freq.get("numbers") or freq.get("date")):
                    vals["Вид"] = doctypes.by_id(freq["type_id"]).short
                    vals["Номер"] = (freq.get("numbers") or [""])[0]
                    vals["Дата"] = iso_to_ru(freq.get("date", ""))
                elif len(entries) > 1:
                    vals["Вид"] = sanitize_component(os.path.splitext(rec.get("name", ""))[0], sp, tr)[:40] or vals["Вид"]
            if b.get("delivery"):
                vals["Вид"] = "Подтверждение_вручения"
                vals["Номер"] = ""
                vals["Дата"] = iso_to_ru((rec.get("req") or {}).get("date", ""))
            tpl = st.get("name_template") or "{Пункт}-{Порядковый}_{Вид}_№{Номер}_от_{Дата}"
            if not st.get("subfolders", True):
                tpl = tpl  # префикс «01-2_» уже в шаблоне
            name = render(tpl, vals, sp, tr)
            left = MAX_PATH - out_root_len - len(pi["folder"]) - 1
            name = fit_length(name, ext, MAX_NAME, left)
            name = unique(name, ext, used)
            size = sum(os.path.getsize(lp(s)) for s in sources if os.path.exists(lp(s)))
            if pages is not None and rec.get("page_count"):
                size = int(size * len(pages) / max(1, rec["page_count"]))
            fp = {"doc_id": d["id"] if d else "", "target": b["target"], "hash": rec.get("hash"), "sources": sources,
                  "pages": pages, "kind": kind, "ops": ops, "out_name": name, "ext": ext, "signed": signed,
                  "do_not_modify": do_not_modify, "est_size": size, "sig_files": sig_companions(rec, files),
                  "title": d["title"] if d else rec.get("name", ""), "state": b.get("state")}
            if lim["file"] and size > lim["file"]:
                fp["over_limit"] = True
                lvl = "red" if signed else "yellow"
                txt = (f"Файл больше лимита «{lim['name']}» ({size / 1048576:.1f} МБ > {lim['file'] / 1048576:.0f} МБ)"
                       + (": файл с ЭЦП не сжимается — загрузите отдельно или выделите в свою часть" if signed else ": будет сжат, при необходимости — разделён на части"))
                pi["warnings"].append({"level": lvl, "code": "over_limit", "text": f"{name}{ext}: {txt}"})
            if lim["formats"] and ext.lstrip(".") not in lim["formats"]:
                pi["warnings"].append({"level": "yellow", "code": "format", "text": f"{name}{ext}: формат может не приниматься порталом"})
            if b.get("state") == "proposed" and d is not None and d["id"] not in unconf_seen:
                unconf_seen.add(d["id"])
                nb = sum(1 for x in d.get("files", []) if x.get("state") == "proposed")
                pi["warnings"].append({"level": "yellow", "code": "unconfirmed", "doc": d["id"],
                                       "text": f"Не подтверждено юристом: {fp['title']} → {rec.get('name')}" + (f" и ещё {nb - 1}" if nb > 1 else "")})
            pi["files"].append(fp)
            result["est_size"] += size
            result["files_count"] += 1 + len(fp["sig_files"])
            # вложения письма — рядом
            if kind in ("eml", "msg"):
                for dh in [h2 for h2, r2 in files.items() if r2.get("parent") == rec.get("hash")]:
                    r2 = files[dh]
                    an = unique(name + "_вложение_" + sanitize_component(os.path.splitext(r2["name"])[0], sp, tr)[:40], os.path.splitext(r2["name"])[1].lower(), used)
                    pi["files"].append({"doc_id": d["id"] if d else "", "target": dh, "hash": dh, "sources": [r2["paths"][0]], "pages": None,
                                        "kind": r2.get("kind"), "ops": [], "out_name": an, "ext": os.path.splitext(r2["name"])[1].lower(),
                                        "signed": bool(r2.get("signed")), "do_not_modify": True, "est_size": r2.get("size", 0),
                                        "sig_files": [], "title": "вложение письма", "state": b.get("state")})
        if st.get("one_pdf_per_item") and len([f for f in pi["files"] if f["ext"] == ".pdf" and not f["signed"]]) > 1:
            pi["merge"] = render("{Пункт}_{Короткое}", {"Пункт": item_no, "Короткое": short}, sp, tr) + ".pdf"
        result["items"].append(pi)
    result["largest"] = sorted(((f["est_size"], (pi["folder"] + "/" if pi["folder"] else "") + f["out_name"] + f["ext"])
                                for pi in result["items"] for f in pi["files"]), reverse=True)[:10]
    if lim["archive"] and result["est_size"] > lim["archive"]:
        result["warnings"].append({"level": "yellow", "code": "archive_limit",
                                   "text": f"Оценка размера пакета {result['est_size'] / 1048576:.1f} МБ больше лимита архива "
                                           f"{lim['archive'] / 1048576:.0f} МБ — архив будет разбит на части по границам пунктов"})
    if lim["count"] and result["files_count"] > lim["count"]:
        result["warnings"].append({"level": "yellow", "code": "count_limit", "text": f"Файлов {result['files_count']}, лимит профиля — {lim['count']}"})
    result["service"] = service_check(project, result)
    return result


def service_check(project: dict, pl: dict) -> list[dict]:
    """Служебные материалы в пакете: примечания, исправления, скрытый текст, метаданные автора, стоп-слова."""
    words = [w.lower() for w in (config.load("service").get("stopwords") or [])]
    files = project["files"]
    out = []
    for pi in pl["items"]:
        for f in pi["files"]:
            rec = files.get(f["hash"], {})
            m = rec.get("meta", {})
            nm = rec.get("name", "")
            if m.get("comments"):
                out.append({"level": "red", "code": "svc_comments", "text": f"{nm}: примечания Word", "hash": f["hash"]})
            if m.get("revisions"):
                out.append({"level": "red", "code": "svc_revisions", "text": f"{nm}: непринятые исправления Word", "hash": f["hash"]})
            if m.get("hidden"):
                out.append({"level": "red", "code": "svc_hidden", "text": f"{nm}: скрытый текст", "hash": f["hash"]})
            author = m.get("pdf_author") or m.get("creator") or m.get("lastModifiedBy")
            if author and f["ext"] in (".pdf", ".docx") and not project["settings"].get("clean_metadata", True):
                out.append({"level": "yellow", "code": "svc_meta", "text": f"{nm}: метаданные автора «{author}»", "hash": f["hash"]})
            low = (nm + " " + (rec.get("req") or {}).get("title", "")).lower()
            hit = [w for w in words if w in low]
            if hit:
                out.append({"level": "red", "code": "svc_stopword", "text": f"{nm}: стоп-слово «{hit[0]}» — возможно, служебный материал", "hash": f["hash"]})
    return out


# --------------------------------------------------------------------------- сборка

def _check_cancel(cancel: threading.Event | None):
    if cancel is not None and cancel.is_set():
        raise BuildError("Сборка отменена")


def build(project: dict, pl: dict, progress=None, cancel: threading.Event | None = None, overwrite: str = "version") -> dict:
    """Собрать пакет по плану. overwrite: version | overwrite."""
    st = project["settings"]
    if not project.get("output_dir"):
        raise BuildError("Не выбрана выходная папка")
    out_dir = lpp(project["output_dir"], 160)
    for s in project.get("sources", []):
        from .paths import is_inside
        if is_inside(out_dir, Path(s)):
            raise BuildError("Выходная папка не может находиться внутри папки материалов")
    out_dir.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(lp(out_dir)).free
    need = pl["est_size"] * 2 + 50 * 1024 * 1024
    if free < need:
        raise BuildError(f"Недостаточно места на диске: нужно около {need / 1048576:.0f} МБ, свободно {free / 1048576:.0f} МБ")
    name = pl["package_name"]
    final = out_dir / name
    version = 1
    if final.exists() or (out_dir / (name + ".zip")).exists():
        if overwrite == "overwrite":
            shutil.rmtree(lp(final), ignore_errors=True)
            for z in out_dir.glob(name + "*.zip"):
                z.unlink()
        else:
            version = 2
            while (out_dir / f"{name}_v{version}").exists() or (out_dir / f"{name}_v{version}.zip").exists():
                version += 1
            name = f"{name}_v{version}"
            final = out_dir / name
    work = out_dir / (name + ".сборка")
    shutil.rmtree(lp(work), ignore_errors=True)
    work.mkdir(parents=True)
    tmp = new_temp("build")
    log: list[dict] = []
    total = sum(len(pi["files"]) for pi in pl["items"]) or 1
    done = 0
    produced: list[dict] = []
    try:
        lim = limits(project)
        for pi in pl["items"]:
            _check_cancel(cancel)
            if not pi["files"]:
                continue
            fdir = work / pi["folder"] if pi["folder"] else work
            fdir.mkdir(parents=True, exist_ok=True)
            item_outputs = []
            for f in pi["files"]:
                _check_cancel(cancel)
                if progress:
                    progress(done, total, f"{pi['folder'] or 'пакет'}: {f['out_name']}{f['ext']}")
                outs = _produce(project, f, fdir, tmp, lim, log, pi)
                for o, srcp in outs:
                    item_outputs.append((o, dict(f, _src=srcp)))
                done += 1
            # один PDF на пункт
            if pi.get("merge"):
                pdfs = [(o, f) for o, f in item_outputs if o.suffix.lower() == ".pdf" and not f["signed"]]
                if len(pdfs) > 1:
                    target = fdir / pi["merge"]
                    pdftools.merge_pdfs([(str(o), f["title"]) for o, f in pdfs], target)
                    for o, _ in pdfs:
                        o.unlink()
                    item_outputs = [(o, f) for o, f in item_outputs if o.exists()] + [(target, pdfs[0][1])]
            for o, f in item_outputs:
                produced.append({"item": pi["number"], "path": o, "title": f["title"], "signed": f["signed"],
                                 "hash_src": f["hash"], "src": f.get("_src")})
        # штамп и сквозная нумерация
        if st.get("stamp") or st.get("page_numbers"):
            counter = 1
            kind_gen = {"иск": "иску", "отзыв": "отзыву"}.get(project.get("doc_kind", "иск"), project.get("doc_kind", "иск"))
            first_in_item: set[str] = set()
            for p in produced:
                if p["path"].suffix.lower() != ".pdf" or p["signed"]:
                    continue
                stamp = None
                if st.get("stamp") and p["item"] not in first_in_item:
                    stamp = f"Приложение № {p['item']} к {kind_gen}"
                    first_in_item.add(p["item"])
                n = pdftools.stamp_and_number(p["path"], stamp, counter if st.get("page_numbers") else None)
                counter += n
        # сводный том
        if st.get("one_pdf_volume"):
            parts = [(str(p["path"]), f"Приложение № {p['item']}. {p['title']}") for p in produced if p["path"].suffix.lower() == ".pdf"]
            if parts:
                vol = work / "Сводный_том.pdf"
                pdftools.merge_pdfs(parts, vol, toc=True, toc_page_title="Оглавление")
                produced.append({"item": "", "path": vol, "title": "Сводный том", "signed": False, "hash_src": ""})
        # хэши и страницы
        for p in produced:
            p["sha256"] = full_sha256(str(p["path"]))
            p["size"] = os.path.getsize(lp(p["path"]))
            p["pages"] = pdftools.page_count(str(p["path"])) if p["path"].suffix.lower() == ".pdf" else None
            p["rel"] = str(p["path"].relative_to(work)).replace("\\", "/")
        # байт-в-байт для файлов с ЭЦП
        for p in produced:
            if p["signed"] and p.get("src"):
                if full_sha256(p["src"]) != p["sha256"]:
                    raise BuildError(f"Файл с ЭЦП изменился при копировании: {p['rel']}")
        # опись и отчёт
        inv_docx = work / "00_Опись_приложений.docx"
        inv_pdf = work / "00_Опись_приложений.pdf"
        write_inventory(project, pl, produced, inv_docx, inv_pdf)
        report_pdf = work / "_Отчёт_проверки.pdf"
        # архив(ы)
        zips = make_archives(project, work, out_dir, name, produced, [inv_docx, inv_pdf] + ([report_pdf] if st.get("include_report_in_zip") else []),
                             lim, cancel, progress)
        write_report(project, pl, produced, log, zips, report_pdf)
        if st.get("include_report_in_zip"):
            # отчёт пишется после архива — добавить его в первый архив
            with zipfile.ZipFile(lp(zips[0]["path"]), "a", zipfile.ZIP_DEFLATED) as z:
                z.write(lp(report_pdf), "_Отчёт_проверки.pdf")
        _check_cancel(cancel)
        if final.exists():
            shutil.rmtree(lp(final), ignore_errors=True)
        os.replace(lp(work), lp(final))
        for p in produced:
            p["path"] = final / p["rel"]
    except BaseException:
        shutil.rmtree(lp(work), ignore_errors=True)
        for z in out_dir.glob(name + "*.zip"):
            try:
                z.unlink()
            except OSError:
                pass
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    rec = {"n": len(project.get("builds", [])) + 1, "time": dt.datetime.now().replace(microsecond=0).isoformat(sep=" "),
           "dir": disp(final), "zips": [disp(z["path"]) for z in zips], "version": version,
           "files": {p["rel"]: p["sha256"] for p in produced}, "log": log[:500]}
    project.setdefault("builds", []).append(rec)
    return {"dir": final, "zips": zips, "produced": produced, "log": log, "record": rec}


def _produce(project: dict, f: dict, fdir: Path, tmp: Path, lim: dict, log: list, pi: dict) -> list[Path]:
    """Подготовить один файл пакета. Исходник только читается."""
    st = project["settings"]
    out = fdir / (f["out_name"] + f["ext"])
    src = Path(f["sources"][0])
    ops = list(f["ops"])
    cur: Path | None = None
    note = []
    if f["do_not_modify"] or not ops:
        shutil.copy2(lp(src), lp(out))
        cur = out
    else:
        work = tmp / (hashlib.sha1(str(out).encode("utf-8")).hexdigest()[:12])
        work.mkdir(parents=True, exist_ok=True)
        cur = src
        if "images_to_pdf" in ops:
            p = work / "img.pdf"
            pdftools.images_to_pdf(f["sources"], p, st.get("autocontrast", False), st.get("crop_sheet", False))
            cur = p
            note.append("изображения → PDF A4" + (f" ({len(f['sources'])} стр.)" if len(f["sources"]) > 1 else ""))
        if "heic_to_jpg" in ops:
            from PIL import Image, ImageOps
            p = work / "photo.jpg"
            ImageOps.exif_transpose(Image.open(lp(src))).convert("RGB").save(p, "JPEG", quality=90)
            cur = p
        if "office_to_pdf" in ops:
            if (project["files"].get(f["hash"], {}).get("meta", {}) or {}).get("revisions") or (project["files"].get(f["hash"], {}).get("meta", {}) or {}).get("comments"):
                note.append("ВНИМАНИЕ: в документе Word есть исправления/примечания")
            conv = extract.office_convert(src, "pdf", work)
            if conv:
                cur = conv
                note.append("Word/Excel → PDF")
            else:
                out = fdir / (f["out_name"] + src.suffix.lower())
                log.append({"level": "yellow", "text": f"{out.name}: MS Office/LibreOffice недоступны — файл приложен как есть"})
                ops = [o for o in ops if o not in ("compress", "ocr_layer", "clean_meta")]
        if "email_to_pdf" in ops:
            p = work / "mail.pdf"
            res = extract.extract_file(src, mode="fast", temp_root=work)
            m = res.get("meta", {})
            body = (res.get("pages") or [{}])[0].get("text", "")
            body = body.split("\n\n", 1)[1] if "\n\n" in body else body
            pdftools.text_to_pdf(m.get("email_subject") or "Электронное письмо",
                                 [f"От: {m.get('email_from', '')}", f"Кому: {m.get('email_to', '')}", f"Дата: {m.get('email_date', '')}",
                                  f"Тема: {m.get('email_subject', '')}"], body, p)
            cur = p
            note.append("письмо → PDF")
        if "text_to_pdf" in ops:
            p = work / "text.pdf"
            pdftools.text_to_pdf(src.stem, [], extract.decode_text(Path(lp(src)).read_bytes()), p)
            cur = p
        if "extract_pages" in ops and f.get("pages") is not None:
            p = work / "pages.pdf"
            pdftools.extract_pages(str(cur), f["pages"], p)
            cur = p
            note.append(f"страницы {f['pages'][0] + 1}–{f['pages'][-1] + 1} из общего файла")
        if "ocr_layer" in ops and cur.suffix.lower() == ".pdf":
            from .indexer import Cache
            cache = project.get("_cache")
            cached = cache.get(f["hash"]) if isinstance(cache, Cache) else None
            if cached:
                pw = {}
                for i, pg in enumerate(cached["extract"].get("pages", [])):
                    if pg.get("words") and pg.get("img_size"):
                        if f.get("pages") is not None:
                            if i in f["pages"]:
                                pw[f["pages"].index(i)] = (pg["words"], pg["img_size"])
                        else:
                            pw[i] = (pg["words"], pg["img_size"])
                if pw:
                    if cur == src:
                        p = work / "layer.pdf"
                        shutil.copy2(lp(cur), lp(p))
                        cur = p
                    pdftools.add_text_layer(cur, pw)
                    note.append("добавлен текстовый слой")
        if "compress" in ops and cur.suffix.lower() == ".pdf":
            p = work / "cmp.pdf"
            ext_cfg = (config.load("service").get("external") or {}).get("pdf_compressor") or {}
            if st.get("use_external_compressor") and pdftools.external_compress(cur, p, ext_cfg.get("path", ""), ext_cfg.get("args", [])):
                note.append("сжат внешней программой")
            else:
                info = pdftools.compress_pdf(cur, p, st.get("compress", "standard"))
                if info["applied"] != "none":
                    note.append(f"сжатие «{info['applied']}»: {info['before'] / 1048576:.2f} → {info['after'] / 1048576:.2f} МБ")
                note.extend(info["notes"])
            cur = p
        if "clean_meta" in ops and cur.suffix.lower() == ".pdf":
            if cur == src:
                p = work / "meta.pdf"
                shutil.copy2(lp(cur), lp(p))
                cur = p
            pdftools.clean_metadata(cur)
        if cur.suffix.lower() == ".docx" and "clean_docx_meta" in ops:
            p = work / "meta.docx"
            shutil.copy2(lp(cur), lp(p))
            pdftools.clean_docx_metadata(p)
            cur = p
        if out.suffix.lower() != cur.suffix.lower() and cur != src:
            out = out.with_suffix(cur.suffix.lower())
        shutil.copy2(lp(cur), lp(out))
        cur = out
    outs = [cur]
    exact_src = str(src) if (f["do_not_modify"] or not f["ops"]) else None
    # лимит размера файла
    if lim["file"] and os.path.getsize(lp(cur)) > lim["file"]:
        if f["signed"] or f["do_not_modify"]:
            log.append({"level": "red", "text": f"{cur.name}: больше лимита, но файл с ЭЦП/«не изменять» — оставлен как есть"})
        elif cur.suffix.lower() == ".pdf":
            p = tmp / ("lim_" + cur.name)
            info = pdftools.compress_pdf(cur, p, "strong" if st.get("compress") == "standard" else "standard")
            if os.path.getsize(lp(p)) < os.path.getsize(lp(cur)):
                shutil.move(str(p), lp(cur))
                note.append(f"дополнительно сжат по лимиту ({info['applied']})")
            if os.path.getsize(lp(cur)) > lim["file"]:
                parts = pdftools.split_pdf_by_size(cur, int(lim["file"] * 0.97), cur.parent, cur.stem)
                cur.unlink()
                outs = parts
                note.append(f"разделён на {len(parts)} части по лимиту {lim['file'] / 1048576:.0f} МБ")
        else:
            log.append({"level": "yellow", "text": f"{cur.name}: больше лимита ({os.path.getsize(lp(cur)) / 1048576:.1f} МБ)"})
    result = [(o, exact_src if len(outs) == 1 else None) for o in outs]
    # подписи ЭЦП рядом
    for sp in f.get("sig_files", []):
        sext = os.path.splitext(sp)[1].lower()
        target = cur.parent / (outs[0].name + sext)
        shutil.copy2(lp(sp), lp(target))
        result.append((target, sp))
    if note:
        log.append({"level": "info", "text": f"{outs[0].name}: " + "; ".join(note)})
    return result


# --------------------------------------------------------------------------- архив

def _zip_one(path: Path, members: list[tuple[Path, str]], password: str = "") -> None:
    if password:
        import pyzipper
        zf = pyzipper.AESZipFile(lp(path), "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES)
        zf.setpassword(password.encode("utf-8"))
    else:
        zf = zipfile.ZipFile(lp(path), "w", zipfile.ZIP_DEFLATED, compresslevel=6)
    with zf:
        for src, arc in members:
            zi = zipfile.ZipInfo.from_file(lp(src), arc)
            zi.compress_type = zipfile.ZIP_STORED if src.suffix.lower() in (".zip", ".jpg", ".jpeg", ".mp4", ".mov", ".mp3", ".png", ".7z", ".rar") else zipfile.ZIP_DEFLATED
            zi.flag_bits |= 0x800   # имена в UTF-8 (бит 11) — кириллица в проводнике Windows
            with open(lp(src), "rb") as fsrc:
                zf.writestr(zi, fsrc.read()) if src.stat().st_size < 64 * 1024 * 1024 else _write_big(zf, zi, fsrc)


def _write_big(zf, zi, fsrc) -> None:
    with zf.open(zi, "w", force_zip64=True) as dst:
        shutil.copyfileobj(fsrc, dst, 1024 * 1024)


def verify_zip(path: Path, members: list[tuple[Path, str]], password: str = "") -> list[str]:
    """Контрольная распаковка во временную папку и сверка числа файлов, размеров и CRC."""
    errors = []
    tmp = new_temp("verify")
    try:
        if password:
            import pyzipper
            zf = pyzipper.AESZipFile(lp(path))
            zf.setpassword(password.encode("utf-8"))
        else:
            zf = zipfile.ZipFile(lp(path))
        with zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if len(infos) != len(members):
                errors.append(f"в архиве {len(infos)} файлов вместо {len(members)}")
            by_name = {i.filename: i for i in infos}
            for src, arc in members:
                i = by_name.get(arc)
                if i is None:
                    errors.append(f"нет в архиве: {arc}")
                    continue
                if not (i.flag_bits & 0x800) and any(ord(c) > 127 for c in arc):
                    errors.append(f"не установлен флаг UTF-8: {arc}")
                target = tmp / f"f{len(errors)}_{abs(hash(arc)) % 10 ** 8}"
                with zf.open(i) as s, open(target, "wb") as d:
                    shutil.copyfileobj(s, d, 1024 * 1024)
                size = target.stat().st_size
                crc = 0
                with open(target, "rb") as fh:
                    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                        crc = zlib.crc32(chunk, crc)
                src_size = os.path.getsize(lp(src))
                if size != src_size or (crc & 0xFFFFFFFF) != (i.CRC & 0xFFFFFFFF) and not password:
                    errors.append(f"не совпадает размер/CRC: {arc}")
                target.unlink()
    except Exception as e:  # noqa: BLE001
        errors.append(f"архив не открывается: {type(e).__name__}: {e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return errors


def make_archives(project: dict, work: Path, out_dir: Path, name: str, produced: list[dict], extra: list[Path],
                  lim: dict, cancel=None, progress=None) -> list[dict]:
    """ZIP с UTF-8, детерминированный порядок по пунктам; при превышении лимита — самостоятельные части по границам пунктов."""
    pw = project["settings"].get("aes_password") or ""
    def arcname(p: Path) -> str:
        return str(p.relative_to(work)).replace("\\", "/")
    by_item: list[tuple[str, list[Path]]] = []
    for p in produced:
        if not by_item or by_item[-1][0] != p["item"]:
            by_item.append((p["item"], []))
        by_item[-1][1].append(p["path"])
    head = [(x, arcname(x)) for x in extra if x.exists()]
    limit = lim["archive"]
    groups: list[list[tuple[str, list[Path]]]] = [[]]
    size = sum(x.stat().st_size for x, _ in head)
    for item, paths in by_item:
        s = sum(p.stat().st_size for p in paths)
        if limit and groups[-1] and size + s > limit * 0.98:
            groups.append([])
            size = 0
        groups[-1].append((item, paths))
        size += s
    zips = []
    k = len(groups)
    for gi, g in enumerate(groups, 1):
        _check_cancel(cancel)
        members = list(head) if gi == 1 else []
        for _item, paths in g:
            members.extend((p, arcname(p)) for p in paths)
        if k == 1:
            zp = out_dir / f"{name}.zip"
        else:
            first, last = g[0][0], g[-1][0]
            zp = out_dir / f"{name}_часть_{gi}_прил_{pad(int(first), 10) if str(first).isdigit() else first}-{pad(int(last), 10) if str(last).isdigit() else last}.zip"
        if progress:
            progress(0, 1, f"Архив: {zp.name}")
        _zip_one(zp, members, pw)
        errors = verify_zip(zp, members, pw)
        zsize = zp.stat().st_size
        zips.append({"path": zp, "files": len(members), "size": zsize, "errors": errors,
                     "over_limit": bool(limit and zsize > limit), "items": [x[0] for x in g]})
        if errors:
            raise BuildError("Контрольная распаковка архива не прошла: " + "; ".join(errors[:5]))
    return zips


# --------------------------------------------------------------------------- опись и отчёт

def _mb(n: int) -> str:
    return f"{n / 1048576:.2f}"


def write_inventory(project: dict, pl: dict, produced: list[dict], docx_path: Path, pdf_path: Path) -> None:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm, Pt
    rows = []
    by_item: dict[str, list[dict]] = {}
    for p in produced:
        by_item.setdefault(str(p["item"]), []).append(p)
    for pi in pl["items"]:
        ps = by_item.get(str(pi["number"]), [])
        files = [p["rel"].split("/")[-1] for p in ps]
        pages = sum(p["pages"] or 0 for p in ps)
        size = sum(p["size"] for p in ps)
        rows.append((pi["number"], pi["text"], files, pages, size))
    tot_files = sum(len(r[2]) for r in rows)
    tot_pages = sum(r[3] for r in rows)
    tot_size = sum(r[4] for r in rows)
    doc = Document()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = sec.page_height, sec.page_width
    for m in ("left_margin", "right_margin"):
        setattr(sec, m, Cm(1.5))
    stl = doc.styles["Normal"]
    stl.font.name = "Times New Roman"
    stl.font.size = Pt(11)
    h = doc.add_paragraph()
    r = h.add_run("Опись приложений")
    r.bold = True
    r.font.size = Pt(14)
    md = project.get("main_doc", {})
    doc.add_paragraph(f"К документу: {Path(md.get('path', '')).name}    Дата формирования: {dt.date.today().strftime('%d.%m.%Y')}")
    t = doc.add_table(rows=1, cols=5)
    t.style = "Table Grid"
    for c, txt in zip(t.rows[0].cells, ["№ пункта", "Наименование по перечню", "Файлы", "Стр.", "Размер, МБ"]):
        c.text = txt
        for run in c.paragraphs[0].runs:
            run.bold = True
    for num, text, files, pages, size in rows:
        cells = t.add_row().cells
        cells[0].text = str(num)
        cells[1].text = text
        cells[2].text = "\n".join(files) if files else "— файл не приложен —"
        cells[3].text = str(pages or "")
        cells[4].text = _mb(size) if size else ""
    widths = [Cm(1.8), Cm(9.5), Cm(11), Cm(1.5), Cm(2.2)]
    for row in t.rows:
        for c, w in zip(row.cells, widths):
            c.width = w
    doc.add_paragraph(f"Итого: файлов — {tot_files}, страниц — {tot_pages}, объём — {_mb(tot_size)} МБ")
    doc.save(lp(docx_path))
    body = "".join(f"<tr><td>{html.escape(str(n))}</td><td>{html.escape(t_)}</td><td>{'<br/>'.join(html.escape(f) for f in fs) or '— файл не приложен —'}</td>"
                   f"<td>{p or ''}</td><td>{_mb(s) if s else ''}</td></tr>" for n, t_, fs, p, s in rows)
    page = (f"<h1>Опись приложений</h1><p>К документу: {html.escape(Path(md.get('path', '')).name)}. "
            f"Дата формирования: {dt.date.today().strftime('%d.%m.%Y')}</p>"
            f"<table><tr><th>№</th><th>Наименование по перечню</th><th>Файлы</th><th>Стр.</th><th>МБ</th></tr>{body}</table>"
            f"<p><b>Итого:</b> файлов — {tot_files}, страниц — {tot_pages}, объём — {_mb(tot_size)} МБ</p>")
    pdftools.html_to_pdf(page, pdf_path, landscape=True)


def all_warnings(project: dict, pl: dict | None = None) -> list[dict]:
    """Сводка предупреждений по уровням для шага «Проверка и сборка» и отчёта."""
    from .listing import checklist, item_completeness
    out = []
    an = project.get("analysis", {})
    for w in an.get("doc_warnings", []):
        out.append({**w, "where": "основной документ"})
    for w in an.get("checks", []):
        out.append({**w, "where": "текст документа"})
    files = project.get("files", {})
    for d in project.get("registry", []):
        if d["status"] in ("excluded", "absent"):
            continue
        for w in d.get("match_warnings", []):
            out.append({**w, "doc": d["id"], "where": d["title"]})
        for b in d.get("files", []):
            rec = files.get(b["target"].split("#")[0])
            if rec:
                for w in rec.get("warnings", []):
                    if w["code"] in ("signed",):
                        continue
                    out.append({**w, "doc": d["id"], "hash": rec["hash"], "where": rec.get("name", "")})
    out.extend({**w, "where": "перечень"} for w in item_completeness(project))
    if project["settings"].get("list_mode") == "compose" or not an.get("list_found", True):
        out.extend({**w, "where": "чек-лист"} for w in checklist(project))
    if pl:
        for pi in pl["items"]:
            for w in pi["warnings"]:
                out.append({**w, "item": pi["number"], "where": f"пункт {pi['number']}"})
        out.extend({**w, "where": "пакет"} for w in pl.get("warnings", []))
        out.extend({**w, "where": "служебные материалы"} for w in pl.get("service", []))
    for h in project.get("related_hints", []):
        out.append({"level": "info", "code": "related", "text": h["text"], "hash": h["file"], "where": "папка"})
    accepted = set(project.get("accepted_warnings", []))
    seen = set()
    res = []
    for w in out:
        key = warning_key(w)
        if key in seen:
            continue
        seen.add(key)
        w["key"] = key
        w["accepted"] = key in accepted
        res.append(w)
    order = {"red": 0, "yellow": 1, "info": 2}
    res.sort(key=lambda w: (order.get(w.get("level"), 3), w.get("where", "")))
    return res


def warning_key(w: dict) -> str:
    return hashlib.sha1(f"{w.get('code')}|{w.get('doc', '')}|{w.get('hash', '')}|{w.get('item', '')}|{w.get('text', '')}".encode("utf-8")).hexdigest()[:16]


def write_report(project: dict, pl: dict, produced: list[dict], log: list[dict], zips: list[dict], path: Path) -> None:
    ws = all_warnings(project, pl)
    lvl_name = {"red": "Проблема", "yellow": "Проверить", "info": "Информация"}
    parts = [f"<h1>Отчёт проверки пакета приложений</h1><p class='small'>Внутренний документ юриста — в суд не направляется. "
             f"Сформирован {dt.datetime.now().strftime('%d.%m.%Y %H:%M')}. Основной документ: "
             f"{html.escape(Path(project.get('main_doc', {}).get('path', '')).name)}</p>"]
    reds = sum(1 for w in ws if w["level"] == "red" and not w["accepted"])
    parts.append(f"<p><b>Итог:</b> пунктов — {len(pl['items'])}, файлов в пакете — {len(produced)}, "
                 f"нерешённых красных предупреждений — {reds}, архивов — {len(zips)}.</p>")
    parts.append("<h2>Предупреждения</h2><table><tr><th>Уровень</th><th>Где</th><th>Описание</th><th>Принято</th></tr>")
    for w in ws:
        parts.append(f"<tr><td class='{w['level']}'>{lvl_name.get(w['level'], w['level'])}</td><td>{html.escape(str(w.get('where', '')))[:120]}</td>"
                     f"<td>{html.escape(w['text'])}</td><td>{'да' if w['accepted'] else ''}</td></tr>")
    parts.append("</table>")
    # документы без файла
    nf = [d for d in project["registry"] if d["status"] not in ("excluded", "absent") and not d.get("files")]
    if nf:
        parts.append("<h2>Документы без файла</h2><ul>" + "".join(f"<li>{html.escape(d['title'])}</li>" for d in nf) + "</ul>")
    ab = [d for d in project["registry"] if d["status"] == "absent"]
    if ab:
        parts.append("<h2>Упомянуты как отсутствующие</h2><ul>" + "".join(f"<li>{html.escape(d['title'])}</li>" for d in ab) + "</ul>")
    # преобразования
    if log:
        parts.append("<h2>Преобразования и сжатие</h2><ul>" + "".join(f"<li class='{x['level']}'>{html.escape(x['text'])}</li>" for x in log) + "</ul>")
    # ручные решения
    hist = project.get("history", [])[-300:]
    if hist:
        parts.append("<h2>Решения юриста</h2><table><tr><th>Время</th><th>Действие</th><th>Подробности</th></tr>" +
                     "".join(f"<tr><td>{html.escape(h['time'])}</td><td>{html.escape(h['action'])}</td><td>{html.escape(h['details'])}</td></tr>" for h in hist) + "</table>")
    # контрольные суммы
    parts.append("<h2>Файлы пакета (SHA-256)</h2><table><tr><th>Файл</th><th>МБ</th><th>SHA-256</th></tr>" +
                 "".join(f"<tr><td>{html.escape(p['rel'])}</td><td>{_mb(p['size'])}</td><td class='small'>{p['sha256']}</td></tr>" for p in produced) + "</table>")
    for z in zips:
        parts.append(f"<p>Архив: {html.escape(Path(z['path']).name)} — {_mb(z['size'])} МБ, файлов {z['files']}, контрольная распаковка: "
                     f"{'успешно' if not z['errors'] else 'ОШИБКИ'}{' — БОЛЬШЕ ЛИМИТА' if z['over_limit'] else ''}</p>")
    pdftools.html_to_pdf("".join(parts), path)
