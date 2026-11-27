"""Командная строка (для тестов и пакетной обработки):

  ПриложенияКИску-консоль.exe --project <файл.приложения.json> --build
  ПриложенияКИску-консоль.exe --main <иск.docx> --folder <папка> [--folder …] --out <выходная папка> [--build] [--accept-proposed]
  ПриложенияКИску-консоль.exe --selftest
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


def _setup_console() -> None:
    """Консоль Windows (cp1252/cp866) не умеет кириллицу и казахские буквы — выводим в UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        except Exception:  # noqa: BLE001
            pass


def _print(*a):
    if sys.stdout is None:
        return
    try:
        print(*a, flush=True)
    except UnicodeEncodeError:
        print(*(str(x).encode("ascii", "replace").decode("ascii") for x in a), flush=True)


def run(argv: list[str]) -> int:
    _setup_console()
    ap = argparse.ArgumentParser(prog="ПриложенияКИску", description="Формирование приложений к процессуальным документам")
    ap.add_argument("--project")
    ap.add_argument("--main")
    ap.add_argument("--folder", action="append", default=[])
    ap.add_argument("--out")
    ap.add_argument("--kind", default="иск")
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--accept-proposed", action="store_true", help="считать жёлтые предложения подтверждёнными (для пакетной обработки)")
    ap.add_argument("--ocr", choices=["fast", "full"], default="fast")
    ap.add_argument("--json", help="сохранить сводку в JSON")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    from . import matcher
    from . import project as P
    from .analyzer import analyze
    from .docreader import read_main_document
    from .indexer import Cache, full_sha256, index_files, scan_sources
    if a.selftest:
        return selftest()
    t0 = time.time()
    if a.project:
        proj = P.load(Path(a.project))
    else:
        if not (a.main and a.folder and a.out):
            ap.error("нужны --project или --main, --folder и --out")
        proj = P.new_project(Path(a.main).stem)
        proj["main_doc"] = {"path": str(Path(a.main).resolve())}
        proj["sources"] = [str(Path(f).resolve()) for f in a.folder]
        proj["output_dir"] = str(Path(a.out).resolve())
        proj["doc_kind"] = a.kind
        proj["settings"]["ocr_mode"] = a.ocr
        proj["_path"] = str(P.default_project_path(proj))
    cache = Cache(P.cache_dir_for(Path(proj["_path"])))
    proj["_cache"] = cache
    if not a.project or not proj.get("registry"):
        _print("Анализ основного документа…")
        doc = read_main_document(proj["main_doc"]["path"])
        an = analyze(doc, proj.get("parties") or None, proj.get("doc_kind", "иск"))
        P.merge_analysis(proj, an)
        proj["main_doc"]["sha256"] = full_sha256(proj["main_doc"]["path"])
        if not proj.get("parties"):
            proj["parties"] = an.parties
        if not an.list_found:
            proj["settings"]["list_mode"] = "compose"
        _print(f"  документов в реестре: {len(proj['registry'])}, пунктов перечня: {len(proj['items'])}")
        _print("Индексация папок…")
        files, skipped = scan_sources(proj["sources"], proj["main_doc"]["path"], proj["output_dir"], proj.get("extra_files"))
        proj["files"] = index_files(files, cache, mode=proj["settings"]["ocr_mode"], parties=proj.get("parties"),
                                    progress=lambda st, m: None, temp_root=P.service_dir_for(Path(proj["_path"])) / "распаковка")
        proj["skipped"] = skipped
        _print(f"  файлов: {len(proj['files'])}, пропущено: {len(skipped)}")
        from .similarity import mark_main_copies
        mc = mark_main_copies(proj, cache)
        if mc:
            _print(f"  копий/редакций основного документа: {len(mc)}")
        matcher.match_all(proj)
        if proj["settings"]["list_mode"] == "compose":
            from .listing import compose_items
            proj["items"] = compose_items(proj)
    if a.accept_proposed:
        for d in proj["registry"]:
            for b in d.get("files", []):
                if b.get("state") in ("auto", "proposed"):
                    b["state"] = "confirmed"
    from .packager import all_warnings, build, plan
    stats = {"green": 0, "yellow": 0, "red": 0}
    for d in proj["registry"]:
        if d["status"] in ("excluded", "absent"):
            continue
        st = d.get("match", "red")
        stats[st if st in stats else "red"] += 1
    _print(f"Сопоставление: зелёных {stats['green']}, жёлтых {stats['yellow']}, красных {stats['red']}")
    pl = plan(proj)
    ws = all_warnings(proj, pl)
    reds = [w for w in ws if w["level"] == "red"]
    _print(f"Предупреждений: красных {len(reds)}, всего {len(ws)}")
    for w in reds[:30]:
        _print("  !", w["text"])
    result = None
    if a.build:
        _print("Сборка пакета…")
        result = build(proj, pl, progress=lambda x, y, m: None)
        _print(f"  пакет: {result['dir']}")
        for z in result["zips"]:
            _print(f"  архив: {z['path']} ({z['size'] / 1048576:.2f} МБ), проверка: {'OK' if not z['errors'] else z['errors']}")
    P.save(proj)
    _print(f"Проект: {proj['_path']}  ({time.time() - t0:.1f} с)")
    if a.json:
        Path(a.json).write_text(json.dumps({"stats": stats, "warnings": ws, "build": str(result["dir"]) if result else None},
                                           ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


def selftest() -> int:
    """Проверка собранной программы: Tesseract и языки rus+kaz+eng, распознавание кириллицы, PDF, шрифты."""
    from PIL import Image, ImageDraw, ImageFont

    from . import ocr
    from .paths import resource
    import pymupdf
    ok = True
    _print("PyMuPDF:", pymupdf.VersionBind)
    cmd, tessdata = ocr.tesseract_cmd()
    langs = ocr.available_langs()
    _print("Tesseract:", cmd or "не найден", "| tessdata:", tessdata, "| языки:", langs)
    for need in ("rus", "kaz", "eng"):
        if need not in langs.split("+"):
            _print("ОШИБКА: нет языка", need)
            ok = False
    font = ImageFont.truetype(str(resource("assets", "fonts", "LiberationSerif-Regular.ttf")), 48)
    img = Image.new("L", (1400, 300), 255)
    ImageDraw.Draw(img).text((40, 60), "ДОГОВОР ЗАЙМА № 45-12/24", fill=0, font=font)
    ImageDraw.Draw(img).text((40, 160), "Төлем тапсырмасы қазан", fill=0, font=font)
    r = ocr.ocr_image(img, try_hard=False)
    _print("OCR:", r.text.replace("\n", " | "), "| качество:", round(r.quality, 2), ("| ошибка: " + r.error) if r.error else "")
    if "ДОГОВОР" not in r.text.upper() or "45-12/24" not in r.text:
        _print("ОШИБКА: распознавание кириллицы не работает")
        ok = False
    _print("Самопроверка:", "успешно" if ok else "ЕСТЬ ОШИБКИ")
    return 0 if ok else 2


def main() -> int:
    return run(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
