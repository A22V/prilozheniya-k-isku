"""Модуль Б: обход папок (крайние случаи раздела 2), хэш, кэш по содержимому, извлечение текста в пуле процессов,
реквизиты файлов, группы фото по страницам."""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import logging
import os
import re
import stat
import threading
import time
from pathlib import Path

from . import extract
from .paths import IS_WIN, is_inside, lp
from .requisites import file_requisites, find_segments, page_integrity

log = logging.getLogger("prilozh")
CACHE_VERSION = 3
SKIP_NAMES = {"thumbs.db", "desktop.ini", ".ds_store", "ehthumbs.db", "~$", "icon\r", ".localized"}
FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
MAX_NESTING = 3


class Cancelled(Exception):
    pass


MEDIA_EXT = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".m4v", ".3gp", ".mp3", ".m4a", ".wav", ".aac", ".ogg", ".flac"}


def big_folder_warning(files: list[dict]) -> str:
    n = len(files)
    size = sum(f.get("size", 0) for f in files)
    if n > 1000 or size > 10 * 1024 ** 3:
        return (f"В папках {n} файлов общим объёмом {size / 1024 ** 3:.1f} ГБ. Обработка продолжается потоково, "
                "но лучше сузить папку или исключить видео и аудио.")
    return ""


def scan_sources(sources: list[str], main_doc: str | None, output_dir: str | None, extra_files: list[str] | None = None,
                 include_hidden: bool = False, log_cb=None, skip_media: bool = False) -> tuple[list[dict], list[dict]]:
    """Список файлов для индексации и список пропущенных (с причиной)."""
    files: list[dict] = []
    skipped: list[dict] = []
    seen: set[str] = set()
    main_norm = os.path.normcase(os.path.abspath(main_doc)) if main_doc else None

    def add(path: str, root: str, st: os.stat_result | None = None):
        ap = os.path.abspath(path)
        key = os.path.normcase(ap)
        if key in seen:
            return
        seen.add(key)
        name = os.path.basename(ap)
        low = name.lower()
        if main_norm and key == main_norm:
            skipped.append({"path": ap, "reason": "основной документ"})
            return
        if output_dir and is_inside(Path(ap), Path(output_dir)):
            skipped.append({"path": ap, "reason": "выходная папка"})
            return
        if not include_hidden and (low in SKIP_NAMES or low.startswith("~$") or low.startswith("._")):
            skipped.append({"path": ap, "reason": "служебный файл"})
            return
        if low.endswith(".приложения.json") or low.endswith(".приложения.json.tmp"):
            skipped.append({"path": ap, "reason": "файл проекта программы"})
            return
        if skip_media and os.path.splitext(low)[1] in MEDIA_EXT:
            skipped.append({"path": ap, "reason": "видео/аудио исключены настройкой"})
            return
        if low.endswith(".lnk") or low.endswith(".url"):
            skipped.append({"path": ap, "reason": "ярлык — не открывается"})
            return
        try:
            st = st or os.stat(lp(ap), follow_symlinks=False)
        except OSError as e:
            skipped.append({"path": ap, "reason": f"нет доступа ({e.strerror or e})"})
            return
        attrs = getattr(st, "st_file_attributes", 0)
        if stat.S_ISLNK(st.st_mode) or attrs & FILE_ATTRIBUTE_REPARSE_POINT and not attrs & (FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS | FILE_ATTRIBUTE_RECALL_ON_OPEN):
            skipped.append({"path": ap, "reason": "символическая ссылка — не открывается"})
            return
        if not include_hidden and attrs & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM):
            skipped.append({"path": ap, "reason": "скрытый/системный файл"})
            return
        rec = {"path": ap, "root": root, "rel": os.path.relpath(ap, root) if root else name, "name": name,
               "size": st.st_size, "mtime": st.st_mtime, "status": "ok"}
        if attrs & (FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS | FILE_ATTRIBUTE_RECALL_ON_OPEN):
            rec["status"] = "cloud"
            rec["reason"] = "файл «только в облаке» — не скачан на компьютер"
        files.append(rec)

    for src in sources:
        src = os.path.abspath(src)
        if os.path.isfile(lp(src)):
            add(src, os.path.dirname(src))
            continue
        if not os.path.isdir(lp(src)):
            skipped.append({"path": src, "reason": "папка недоступна (отключён диск или сеть?)"})
            continue
        stack = [src]
        while stack:
            d = stack.pop()
            try:
                with os.scandir(lp(d)) as it:
                    entries = sorted(it, key=lambda e: e.name.lower())
            except PermissionError:
                skipped.append({"path": d, "reason": "нет прав на чтение папки"})
                if log_cb:
                    log_cb(f"Нет прав на чтение папки: {d}")
                continue
            except OSError as e:
                skipped.append({"path": d, "reason": f"папка недоступна ({e.strerror or e})"})
                continue
            subdirs = []
            for e in entries:
                full = os.path.join(d, e.name)
                try:
                    if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()):
                        skipped.append({"path": full, "reason": "ссылка/точка соединения — не открывается"})
                        continue
                    if e.is_dir(follow_symlinks=False):
                        low = e.name.lower()
                        if low in ("$recycle.bin", "system volume information", ".git", "__macosx"):
                            continue
                        if output_dir and is_inside(Path(full), Path(output_dir)):
                            continue
                        if low.endswith("_служебное") or low.endswith(".сборка"):
                            skipped.append({"path": full, "reason": "служебная папка программы"})
                            continue
                        if any(os.path.exists(lp(os.path.join(full, n))) for n in ("00_Опись_приложений.pdf", "00_Опись_приложений.docx")):
                            skipped.append({"path": full, "reason": "ранее собранный пакет приложений"})
                            continue
                        try:
                            a = e.stat(follow_symlinks=False)
                            if not include_hidden and getattr(a, "st_file_attributes", 0) & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM):
                                skipped.append({"path": full, "reason": "скрытая папка"})
                                continue
                        except OSError:
                            pass
                        subdirs.append(full)
                    else:
                        add(full, src, e.stat(follow_symlinks=False))
                except OSError as ex:
                    skipped.append({"path": full, "reason": f"нет доступа ({ex.strerror or ex})"})
            stack.extend(reversed(subdirs))
    for f in extra_files or []:
        add(f, os.path.dirname(os.path.abspath(f)))
    return files, skipped


def file_hash(path: str, size: int | None = None) -> str:
    """SHA-256 содержимого. Для медиа > 256 МБ — быстрый хэш (размер + начало + конец)."""
    h = hashlib.sha256()
    size = size if size is not None else os.path.getsize(lp(path))
    with open(lp(path), "rb") as f:
        if size > 256 * 1024 ** 2:
            h.update(str(size).encode())
            h.update(f.read(8 * 1024 ** 2))
            f.seek(-8 * 1024 ** 2, 2)
            h.update(f.read())
            return "q" + h.hexdigest()[:39]
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def full_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(lp(path), "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class Cache:
    def __init__(self, root: Path):
        from .paths import lpp
        self.root = lpp(root, 120)
        self.root.mkdir(parents=True, exist_ok=True)

    def _p(self, h: str) -> Path:
        return self.root / h[:2] / f"{h}.json"

    def get(self, h: str) -> dict | None:
        p = self._p(h)
        if not p.exists():
            return None
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("v") != CACHE_VERSION:
                return None
            return d
        except (OSError, ValueError):
            return None

    def put(self, h: str, data: dict) -> None:
        p = self._p(h)
        p.parent.mkdir(parents=True, exist_ok=True)
        data["v"] = CACHE_VERSION
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)

    def clear(self) -> None:
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)


def _work(path: str, mode: str, passwords: list[str], timeout: int, temp_root: str | None) -> dict:
    res = extract.extract_file(Path(path), mode=mode, passwords=passwords, timeout=timeout,
                               temp_root=Path(temp_root) if temp_root else None)
    return res


def _pool_init():
    os.environ["OMP_THREAD_LIMIT"] = "1"


def summarize(entry: dict, res: dict, parties: list[dict] | None, check_signatures: bool = False) -> dict:
    """Запись о файле для проекта (без полного текста — он в кэше)."""
    req = file_requisites(res, entry["name"], os.path.basename(os.path.dirname(entry["path"])), parties)
    integ = page_integrity(res)
    if check_signatures and res.get("kind") == "pdf" and res.get("page_count", 0) >= 2 and \
            (res.get("meta", {}).get("kind_detail") in ("scan", "mixed")):
        from .requisites import unsigned_pages
        miss = unsigned_pages(Path(entry["path"]), "pdf", res["page_count"])
        if miss:
            integ.append({"code": "unsigned", "level": "yellow",
                          "text": f"Листы без подписи/визы внизу: {', '.join(map(str, miss[:20]))} (проверьте)"})
    segs = find_segments(res, parties) if res.get("kind") == "pdf" and res.get("page_count", 0) >= 2 else []
    meta = res.get("meta", {})
    warnings = list(res.get("warnings", [])) + integ
    if segs:
        warnings.append({"code": "multi_doc", "level": "yellow",
                         "text": f"В файле, похоже, несколько документов ({len(segs)}): можно разрезать по страницам"})
    pages = res.get("pages", [])
    q = [p.get("quality", 1.0) for p in pages if p.get("source") in ("ocr", "text")]
    return {
        "kind": res.get("kind"), "page_count": res.get("page_count", 0), "req": req, "warnings": warnings,
        "signed": bool(meta.get("signed")), "encrypted": bool(meta.get("encrypted")),
        "scan": meta.get("kind_detail") == "scan" or res.get("kind") in extract.IMAGE_KINDS,
        "ocr_pending": sum(1 for p in pages if p.get("source") == "pending_ocr"),
        "quality": round(min(q), 3) if q else None, "meta": {k: v for k, v in meta.items() if k in (
            "exif_date", "exif_datetime", "pdf_author", "creator", "lastModifiedBy", "revisions", "comments", "hidden",
            "colored", "strike", "macros", "email_subject", "email_from", "email_date_iso", "duration_sec", "media",
            "restricted", "pages", "scan_pages", "text_pages", "signature_file", "bilingual", "width", "height")},
        "segments": segs, "derived": res.get("derived", []), "error": res.get("error", ""),
        "bilingual": any(p.get("bilingual") for p in pages),
    }


def index_files(entries: list[dict], cache: Cache, mode: str = "fast", workers: int | None = None,
                parties: list[dict] | None = None, passwords: list[str] | None = None, timeout: int = 120,
                progress=None, cancel: threading.Event | None = None, pause: threading.Event | None = None,
                temp_root: Path | None = None, existing: dict | None = None, check_signatures: bool = False) -> dict:
    """Индексация: возвращает {hash: запись файла}. Дубликаты по хэшу сводятся в одну запись с несколькими путями."""
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    if temp_root is not None:
        from .paths import lpp
        temp_root = lpp(temp_root, 150)
    out: dict[str, dict] = {}
    path_to_hash: dict[str, str] = {}
    if existing:
        for h, rec in existing.items():
            for p in rec.get("paths", []):
                path_to_hash[os.path.normcase(p)] = h
    queue = [dict(e, level=0) for e in entries]
    stats = {"total": len(queue), "done": 0, "ocr": 0, "errors": 0, "cached": 0, "start": time.time()}

    def emit(msg=""):
        if progress:
            progress(dict(stats), msg)

    pending: dict[cf.Future, tuple[dict, str]] = {}
    executor = cf.ProcessPoolExecutor(max_workers=workers, initializer=_pool_init) if workers > 1 else None

    def finish(entry: dict, h: str, res: dict, from_cache: bool):
        rec = out.get(h)
        if rec is None:
            s = summarize(entry, res, parties, check_signatures)
            rec = {"hash": h, "paths": [], "rels": [], "name": entry["name"], "size": entry["size"], "mtime": entry["mtime"],
                   "status": "ok", **s, "parent": entry.get("parent", ""), "level": entry.get("level", 0)}
            out[h] = rec
            if not from_cache:
                cache.put(h, {"extract": res, "mode": mode})
            for dp in s.get("derived", []):
                if entry.get("level", 0) < MAX_NESTING:
                    try:
                        st = os.stat(lp(dp))
                    except OSError:
                        continue
                    queue.append({"path": dp, "root": os.path.dirname(dp), "rel": os.path.basename(dp), "name": os.path.basename(dp),
                                  "size": st.st_size, "mtime": st.st_mtime, "status": "ok", "parent": h,
                                  "level": entry.get("level", 0) + 1, "derived": True})
                    stats["total"] += 1
        if entry["path"] not in rec["paths"]:
            rec["paths"].append(entry["path"])
            rec["rels"].append(entry.get("rel", entry["name"]))
        if len(rec["paths"]) > 1:
            rec["duplicate_names"] = [os.path.basename(p) for p in rec["paths"]]
        stats["done"] += 1
        if any(p.get("source") == "ocr" for p in res.get("pages", [])):
            stats["ocr"] += 1
        if res.get("error"):
            stats["errors"] += 1
        emit(entry["name"])

    i = 0
    try:
        while i < len(queue) or pending:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            while pause is not None and pause.is_set():
                time.sleep(0.2)
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
            # поставить задачи
            while i < len(queue) and len(pending) < workers * 2:
                e = queue[i]
                i += 1
                if e.get("status") != "ok":
                    h = "x" + hashlib.sha1(e["path"].encode("utf-8")).hexdigest()[:39]
                    out[h] = {"hash": h, "paths": [e["path"]], "rels": [e.get("rel", e["name"])], "name": e["name"],
                              "size": e["size"], "mtime": e["mtime"], "status": e["status"], "kind": "cloud",
                              "page_count": 0, "req": {}, "warnings": [{"code": "cloud", "level": "red", "text": e.get("reason", "")}],
                              "signed": False, "encrypted": False, "scan": False, "segments": [], "derived": [], "meta": {}}
                    stats["done"] += 1
                    continue
                try:
                    h = file_hash(e["path"], e["size"])
                except PermissionError:
                    h = "x" + hashlib.sha1(e["path"].encode("utf-8")).hexdigest()[:39]
                    out[h] = {"hash": h, "paths": [e["path"]], "rels": [e.get("rel", e["name"])], "name": e["name"], "size": e["size"],
                              "mtime": e["mtime"], "status": "locked", "kind": "locked", "page_count": 0, "req": {},
                              "warnings": [{"code": "locked", "level": "red", "text": "Файл открыт другой программой. Закройте его и нажмите «Повторить»"}],
                              "signed": False, "encrypted": False, "scan": False, "segments": [], "derived": [], "meta": {}}
                    stats["done"] += 1
                    stats["errors"] += 1
                    continue
                except OSError as ex:
                    h = "x" + hashlib.sha1(e["path"].encode("utf-8")).hexdigest()[:39]
                    out[h] = {"hash": h, "paths": [e["path"]], "rels": [e.get("rel", e["name"])], "name": e["name"], "size": e["size"],
                              "mtime": e["mtime"], "status": "error", "kind": "error", "page_count": 0, "req": {},
                              "warnings": [{"code": "io", "level": "red", "text": f"Файл не читается: {ex.strerror or ex}"}],
                              "signed": False, "encrypted": False, "scan": False, "segments": [], "derived": [], "meta": {}}
                    stats["done"] += 1
                    stats["errors"] += 1
                    continue
                if h in out:
                    finish(e, h, {}, True)
                    continue
                cached = cache.get(h)
                if cached and (cached.get("mode") == "full" or mode == "fast"):
                    stats["cached"] += 1
                    finish(e, h, cached["extract"], True)
                    continue
                if executor is None:
                    try:
                        res = _work(e["path"], mode, passwords or [], timeout, str(temp_root) if temp_root else None)
                    except Exception as ex:  # noqa: BLE001
                        res = {"kind": "error", "pages": [], "page_count": 0, "meta": {}, "derived": [],
                               "warnings": [{"code": "crash", "level": "red", "text": f"Ошибка обработки: {type(ex).__name__}"}], "error": str(ex)}
                    finish(e, h, res, False)
                else:
                    fut = executor.submit(_work, e["path"], mode, passwords or [], timeout, str(temp_root) if temp_root else None)
                    pending[fut] = (e, h)
            if pending:
                done, _ = cf.wait(list(pending), timeout=0.3, return_when=cf.FIRST_COMPLETED)
                for fut in done:
                    e, h = pending.pop(fut)
                    try:
                        res = fut.result()
                    except cf.process.BrokenProcessPool:
                        executor.shutdown(wait=False, cancel_futures=True)
                        executor = cf.ProcessPoolExecutor(max_workers=workers, initializer=_pool_init)
                        res = {"kind": "error", "pages": [], "page_count": 0, "meta": {}, "derived": [],
                               "warnings": [{"code": "crash", "level": "red", "text": "Сбой при обработке файла — пропущен"}], "error": "crash"}
                        for f2, (e2, h2) in list(pending.items()):
                            queue.append(e2)
                        pending.clear()
                    except Exception as ex:  # noqa: BLE001
                        res = {"kind": "error", "pages": [], "page_count": 0, "meta": {}, "derived": [],
                               "warnings": [{"code": "crash", "level": "red", "text": f"Ошибка обработки: {type(ex).__name__}"}], "error": str(ex)}
                    finish(e, h, res, False)
    finally:
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)
    # старые .doc: Word иногда не запускается из фоновых процессов — повторяем в основном
    for h, rec in out.items():
        if rec.get("kind") == "doc" and any(w.get("code") == "doc_unread" for w in rec.get("warnings", [])):
            if cancel is not None and cancel.is_set():
                break
            emit(f"Word: {rec['name']}")
            try:
                res = extract.extract_file(Path(rec["paths"][0]), mode=mode, timeout=timeout)
            except Exception:  # noqa: BLE001
                continue
            if any((pg.get("text") or "").strip() for pg in res.get("pages", [])):
                cache.put(h, {"extract": res, "mode": mode})
                s = summarize({"name": rec["name"], "path": rec["paths"][0]}, res, parties)
                rec.update(s)
    group_photo_series(out)
    emit("Готово")
    return out


SERIES_RE = re.compile(r"^(?P<stem>.*?)[\s_\-()]*(?P<n>\d{1,4})\)?$")


def group_photo_series(files: dict[str, dict]) -> None:
    """Фото по страницам одного документа: изображения в одной папке с общим началом имени и номерами подряд."""
    by_dir: dict[tuple[str, str], list[dict]] = {}
    for rec in files.values():
        if rec.get("kind") not in extract.IMAGE_KINDS or not rec.get("paths"):
            continue
        p = rec["paths"][0]
        stem = os.path.splitext(os.path.basename(p))[0]
        m = SERIES_RE.match(stem)
        if not m:
            continue
        key = (os.path.dirname(p), re.sub(r"\d", "#", m.group("stem").lower()))
        by_dir.setdefault(key, []).append(rec)
    for (_d, _stem), recs in by_dir.items():
        if len(recs) < 2:
            continue
        # только если у одного файла есть заголовок документа, а у остальных — нет (продолжение)
        titled = [r for r in recs if r.get("req", {}).get("type_id")]
        if len(titled) != 1 or len(recs) > 40:
            continue
        # порядок: нумерация на листе → время съёмки → имя
        def page_no(r):
            from .requisites import _page_numbers
            nums = _page_numbers([{"text": (r.get("_text") or "")}])
            return nums[0][1] if nums else None
        order_src = "имя файла"
        recs_sorted = sorted(recs, key=lambda r: os.path.basename(r["paths"][0]).lower())
        times = [r.get("meta", {}).get("exif_datetime") for r in recs]
        if all(times):
            by_time = sorted(recs, key=lambda r: r["meta"]["exif_datetime"])
            if [r["hash"] for r in by_time] != [r["hash"] for r in recs_sorted]:
                order_src = "имя файла (время съёмки расходится — проверьте порядок)"
        gid = "G" + recs_sorted[0]["hash"][:8]
        for i, r in enumerate(recs_sorted):
            r["series"] = {"id": gid, "pos": i, "size": len(recs_sorted), "order": order_src}
        lead = titled[0]
        lead["series_lead"] = True
