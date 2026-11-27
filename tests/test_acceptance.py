"""Приёмка на тестовом наборе с ловушками (раздел 15) и сводный перечень крайних случаев (раздел 13)."""
import hashlib
import json
import os
import shutil
import socket
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def case(tmp_path_factory):
    base = tmp_path_factory.mktemp("case")
    import make_testset
    make_testset.main(str(base))
    return base


@pytest.fixture(scope="module")
def built(case, tmp_path_factory):
    """Полный прогон: анализ → индексация → сопоставление → сборка — без сети."""
    os.environ["PRILOZH_DATA"] = str(tmp_path_factory.mktemp("data"))
    out = tmp_path_factory.mktemp("out")
    before = {str(p): sha(p) for p in case.rglob("*") if p.is_file()}
    real_connect = socket.socket.connect
    calls = []

    def guard(self, *a, **k):
        calls.append(a)
        raise OSError("сетевой запрос запрещён в тесте")
    socket.socket.connect = guard
    try:
        from prilozh import matcher
        from prilozh import project as P
        from prilozh.analyzer import analyze
        from prilozh.docreader import read_main_document
        from prilozh.indexer import Cache, index_files, scan_sources
        from prilozh.packager import all_warnings, build, plan
        proj = P.new_project("Тест")
        proj["main_doc"] = {"path": str(case / "Иск.docx")}
        proj["sources"] = [str(case / "Материалы")]
        proj["output_dir"] = str(out)
        proj["_path"] = str(P.default_project_path(proj))
        an = analyze(read_main_document(proj["main_doc"]["path"]))
        P.merge_analysis(proj, an)
        proj["parties"] = an.parties
        files, skipped = scan_sources(proj["sources"], proj["main_doc"]["path"], str(out))
        cache = Cache(P.cache_dir_for(Path(proj["_path"])))
        proj["_cache"] = cache
        proj["files"] = index_files(files, cache, parties=proj["parties"], workers=1, temp_root=out / "tmp")
        proj["skipped"] = skipped
        matcher.match_all(proj)
        auto = {d["id"]: [b["target"] for b in d.get("files", []) if b["state"] == "auto"] for d in proj["registry"]}
        for d in proj["registry"]:
            for b in d.get("files", []):
                b["state"] = "confirmed"
        pl = plan(proj)
        res = build(proj, pl)
        ws = all_warnings(proj, pl)
        P.save(proj)
    finally:
        socket.socket.connect = real_connect
    after = {str(p): sha(p) for p in case.rglob("*") if p.is_file()}
    return {"proj": proj, "res": res, "ws": ws, "before": before, "after": after, "net": calls, "auto": auto, "an": an, "out": out}


def texts(ws):
    return "\n".join(w["text"] for w in ws)


def doc_by(proj, title_part):
    return next(d for d in proj["registry"] if title_part in d["title"])


# ---------------------------------------------------------------- критерии приёмки

def test_no_network(built):
    assert built["net"] == []


def test_sources_unchanged(built):
    assert built["before"] == built["after"]


def test_references_found(built):
    titles = {d["title"] for d in built["proj"]["registry"]}
    expect = ["Договор займа № 45-12/24", "Платёжное поручение № 101", "Платёжное поручение № 103", "Письмо № 93", "Претензия № 701",
              "Претензия № 708", "Претензия № 744", "Ответ № 18", "Письмо № 16-01-25/456", "Письмо № 123 от 05.06.2024",
              "Письмо № 123 от 11.11.2025", "Договор подряда № 07/03-ДГП", "Акт осмотра от 19.11.2025", "Договор поставки № 12",
              "Договор аренды № 5/А", "Согласие прокурора № 2-04-25", "Акт сверки от 30.09.2025", "Письмо № 321", "Письмо № 600",
              "Дополнительное соглашение № 1", "Дополнительное соглашение № 2", "Дополнительное соглашение № 3"]
    missing = [e for e in expect if not any(e in t for t in titles)]
    assert not missing


def test_no_false_references(built):
    titles = " | ".join(d["title"] for d in built["proj"]["registry"])
    for bad in ("1570", "416-I", "№ 6 ", "120340012345", "999", "№ 77"):
        assert bad not in titles


def test_no_wrong_green(built):
    """Зелёные (автопринятые) сопоставления, оказавшиеся неверными, — 0."""
    proj = built["proj"]
    expected = {"Платёжное поручение № 101": "pp_101.pdf", "Письмо № 123 от 05.06.2024": "Альфа 123.pdf",
                "Письмо № 123 от 11.11.2025": "Бета 123.pdf", "Претензия № 708": "Претензия 708.pdf",
                "Согласие прокурора": "Согласие прокурора.pdf", "Договор подряда": "Подряд ДГП 07-03.pdf"}
    for d in proj["registry"]:
        for t in built["auto"].get(d["id"], []):
            rec = proj["files"][t.split("#")[0]]
            for k, v in expected.items():
                if k in d["title"]:
                    assert any(os.path.basename(p) == v for p in rec["paths"]), (d["title"], rec["paths"])
    # поставка с опечаткой в дате — не зелёная
    d = doc_by(proj, "Договор поставки")
    assert not built["auto"][d["id"]]


def test_auto_share(built):
    proj = built["proj"]
    docs = [d for d in proj["registry"] if d["status"] not in ("absent", "excluded")]
    matched = [d for d in docs if d.get("files")]
    assert len(matched) / len(docs) >= 0.85


def test_traps_detected(built):
    t = texts(built["ws"])
    assert "Проверьте дату: в тексте «27.07.2024», в файле «27.11.2024»" in t          # опечатка в дате
    assert "пропущены листы: 3" in t                                                   # пропущенный лист
    assert "указано 6 шт., найдено 5" in t                                             # серия платёжек
    assert "приложение № 9" in t and "пункт 10" in t                                   # ссылка на приложение
    assert "датирован раньше документа, на который отвечает" in t                      # ответ раньше запроса
    assert "версии документа" in t                                                     # Word и скан
    assert "Дата в файле не распознана" in t                                           # рукописная дата
    assert "несколько документов" in t                                                 # общий скан
    assert "непринятые исправления" in t                                               # исправления в иске
    struck = built["proj"]["analysis"]["struck"]
    assert any("999" in s["numbers"] for s in struck)                                  # документ из зачёркнутого
    f = built["proj"]["files"]
    draft = next(r for r in f.values() if "Черновик" in r["name"])
    assert any(w["code"] == "comments" for w in draft["warnings"])                     # черновик с примечаниями
    dup = [r for r in f.values() if len(r["paths"]) > 1]
    assert any(any("Скан_0007" in p for p in r["paths"]) for r in dup)                 # дубликат под другим именем
    deep = [r for r in f.values() if "смене реквизитов" in r["name"]]
    assert deep and deep[0]["req"]["numbers"]                                          # длинные кириллические пути
    letters = [d for d in built["proj"]["registry"] if d["title"].startswith("Письмо № 123")]
    assert len(letters) == 2                                                           # одинаковый номер у разных сторон
    akt = doc_by(built["proj"], "Акт осмотра")
    assert akt.get("files")                                                            # фото листа под углом


def test_signed_byte_identical(built, case):
    res = built["res"]
    signed = [p for p in res["produced"] if p["signed"] and p["path"].suffix == ".pdf"]
    assert signed
    assert sha(signed[0]["path"]) == sha(case / "Материалы" / "Прочее" / "Согласие прокурора.pdf")
    assert any(p["path"].name.endswith(".pdf.cms") for p in res["produced"])


def test_zip_utf8_and_verified(built):
    z = built["res"]["zips"][0]
    assert not z["errors"]
    with zipfile.ZipFile(z["path"]) as zf:
        assert all(i.flag_bits & 0x800 for i in zf.infolist() if any(ord(c) > 127 for c in i.filename))
        names = [i.filename for i in zf.infolist()]
        assert names == sorted(names, key=lambda n: (not n.startswith("00_"), n))
        assert "_Отчёт_проверки.pdf" not in names


def test_package_structure(built):
    d = Path(built["res"]["dir"])
    assert (d / "00_Опись_приложений.docx").exists() and (d / "00_Опись_приложений.pdf").exists()
    assert (d / "_Отчёт_проверки.pdf").exists()
    folders = sorted(p.name for p in d.iterdir() if p.is_dir())
    assert folders[0].startswith("01_") and all(len(str(p)) <= 240 + len(str(d.parent)) for p in d.rglob("*"))
    assert not any(not any(x.iterdir()) for x in d.iterdir() if x.is_dir())       # пустые папки не создаются


def test_project_roundtrip(built):
    from prilozh import project as P
    p = Path(built["proj"]["_path"])
    loaded = P.load(p)
    assert len(loaded["registry"]) == len(built["proj"]["registry"])
    P.save(loaded)
    P.save(loaded)
    backups = list((P.service_dir_for(p) / "резервные_копии").glob("*.json"))
    assert backups


# ---------------------------------------------------------------- раздел 13

def test_no_list_section_suggests_compose(tmp_path):
    from docx import Document
    from prilozh.analyzer import analyze
    from prilozh.docreader import read_main_document
    d = Document()
    d.add_paragraph("Истец: ТОО «Гамма»")
    d.add_paragraph("Письмом № 5 от 01.02.2025 Ответчик признал долг.")
    p = tmp_path / "x.docx"
    d.save(p)
    an = analyze(read_main_document(p))
    assert not an.list_found and any(c["code"] == "no_list" for c in an.checks)


def test_list_gap_and_duplicate(tmp_path):
    from docx import Document
    from prilozh.analyzer import analyze
    from prilozh.docreader import read_main_document
    d = Document()
    for _ in range(25):
        d.add_paragraph("Текст искового заявления.")
    d.add_paragraph("Приложение:")
    for t in ("1. Письмо № 1 от 01.01.2025", "2. Письмо № 2 от 02.01.2025", "4. Письмо № 4 от 04.01.2025", "4. Письмо № 5 от 05.01.2025"):
        d.add_paragraph(t)
    p = tmp_path / "x.docx"
    d.save(p)
    an = analyze(read_main_document(p))
    codes = {c["code"] for c in an.checks}
    assert "list_gap" in codes and "list_dup" in codes
    assert [it["number"] for it in an.items] == ["1", "2", "4", "4"]


def test_item_with_many_docs():
    from prilozh.analyzer import parse_list_items
    from prilozh.docreader import Para
    paras = [Para(0, "Приложение:"), Para(1, "1. Претензии № 1, № 2, № 3, № 4, № 5, № 6, № 7, № 8, № 9, № 10, № 11 от 01.01.2025")]
    items = parse_list_items(paras, 0, 2, "")
    from prilozh.refs import extract
    from prilozh.textnorm import prepare_text
    assert len(extract(prepare_text(items[0]["text"]))) == 11


def test_safe_archive_extraction(tmp_path):
    from prilozh.extract import extract_file
    z = tmp_path / "a.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../evil.txt", "x")
        zf.writestr("/abs.txt", "x")
        zf.writestr("ok/док.txt", "Письмо № 1 от 01.01.2025")
    res = extract_file(z, temp_root=tmp_path / "t")
    assert len(res["derived"]) == 1 and res["derived"][0].endswith("док.txt")
    assert not (tmp_path / "evil.txt").exists()


def test_empty_corrupt_wrong_extension(tmp_path):
    from prilozh.extract import detect_kind, extract_file
    (tmp_path / "e.pdf").write_bytes(b"")
    (tmp_path / "c.pdf").write_bytes(b"%PDF-1.7 broken")
    import pymupdf
    doc = pymupdf.open()
    doc.new_page()
    doc.save(tmp_path / "real.jpg")
    assert extract_file(tmp_path / "e.pdf")["kind"] == "empty"
    assert any(w["level"] == "red" for w in extract_file(tmp_path / "c.pdf")["warnings"])
    assert detect_kind(tmp_path / "real.jpg") == "pdf"


def test_skip_rules(tmp_path):
    from prilozh.indexer import scan_sources
    (tmp_path / "Thumbs.db").write_bytes(b"x")
    (tmp_path / "~$Иск.docx").write_bytes(b"x")
    (tmp_path / "a.lnk").write_bytes(b"x")
    (tmp_path / "ok.txt").write_text("x")
    if hasattr(os, "symlink"):
        try:
            os.symlink(tmp_path / "ok.txt", tmp_path / "link.txt")
        except OSError:
            pass
    files, skipped = scan_sources([str(tmp_path)], None, None)
    assert [Path(f["path"]).name for f in files] == ["ok.txt"]


def test_output_inside_source_rejected(tmp_path, built):
    from prilozh.packager import BuildError, build, plan
    proj = json.loads(json.dumps({k: v for k, v in built["proj"].items() if not k.startswith("_")}))
    proj["output_dir"] = str(Path(proj["sources"][0]) / "out")
    with pytest.raises(BuildError):
        build(proj, plan(proj))


def test_not_enough_space(monkeypatch, built):
    from prilozh import packager
    from collections import namedtuple
    proj = json.loads(json.dumps({k: v for k, v in built["proj"].items() if not k.startswith("_")}))
    DU = namedtuple("DU", "total used free")
    monkeypatch.setattr(packager.shutil, "disk_usage", lambda p: DU(10, 10, 1))
    with pytest.raises(packager.BuildError, match="места"):
        packager.build(proj, packager.plan(proj))


def test_existing_package_new_version(built):
    from prilozh.packager import build, plan
    proj = json.loads(json.dumps({k: v for k, v in built["proj"].items() if not k.startswith("_")}))
    res = build(proj, plan(proj), overwrite="version")
    assert res["dir"].name.endswith("_v2")
    assert Path(built["res"]["dir"]).exists()


def test_file_changed_after_binding(built):
    from prilozh import project as P
    proj = json.loads(json.dumps({k: v for k, v in built["proj"].items() if not k.startswith("_")}))
    files = proj["files"]
    d = next(x for x in proj["registry"] if x.get("files"))
    h = d["files"][0]["target"].split("#")[0]
    new = {k: v for k, v in files.items() if k != h}
    rec = dict(files[h])
    rec["hash"] = "changed"
    new["changed"] = rec
    diff = P.rescan_diff(proj, new)
    assert any(a["code"] == "file_changed" for a in diff["alerts"])


def test_tie_not_auto():
    from prilozh import matcher
    d = {"id": "D1", "type_id": "pismo", "numbers": [{"num": "5", "kind": "own"}], "date": "2025-01-01", "author": "",
         "status": "proposed", "flags": {}, "mentions": [], "files": []}
    f = {"h1": {"hash": "h1", "status": "ok", "kind": "pdf", "name": "a.pdf", "paths": ["a.pdf"], "req": {"type_id": "pismo", "numbers": ["5"], "date": "2025-01-01"}, "segments": []},
         "h2": {"hash": "h2", "status": "ok", "kind": "pdf", "name": "b.pdf", "paths": ["b.pdf"], "req": {"type_id": "uvedomlenie", "numbers": ["5"], "date": "2025-01-01"}, "segments": []}}
    proj = {"registry": [d], "files": f, "settings": {}, "items": []}
    matcher.match_all(proj)
    assert not any(b["state"] == "auto" for b in d["files"])


def test_signed_over_limit_not_compressed(built):
    from prilozh.packager import plan
    proj = json.loads(json.dumps({k: v for k, v in built["proj"].items() if not k.startswith("_")}))
    proj["settings"]["limits_custom"] = {"max_file_mb": 0.001}
    pl = plan(proj)
    sw = [w for pi in pl["items"] for w in pi["warnings"] if w["code"] == "over_limit" and "ЭЦП" in w["text"]]
    assert sw and all("compress" not in f["ops"] for pi in pl["items"] for f in pi["files"] if f["signed"])


def test_archive_split_by_items(built):
    from prilozh.packager import build, plan
    proj = json.loads(json.dumps({k: v for k, v in built["proj"].items() if not k.startswith("_")}))
    proj["settings"]["limits_custom"] = {"max_archive_mb": 2}
    res = build(proj, plan(proj), overwrite="version")
    assert len(res["zips"]) > 1 and all(not z["errors"] for z in res["zips"])
    assert all("_часть_" in Path(z["path"]).name for z in res["zips"])


def test_compression_keeps_readability(tmp_path, case):
    from prilozh.pdftools import compress_pdf
    src = case / "Материалы" / "Договоры и ДС" / "Подряд ДГП 07-03.pdf"
    info = compress_pdf(src, tmp_path / "c.pdf", "strong")
    assert (tmp_path / "c.pdf").exists() and info["after"] <= info["before"]


def test_deep_output_folder(case, tmp_path):
    """Выходная папка с путём > 200 символов: кэш, проект, пакет и архив создаются (префикс \\\\?\\ на Windows)."""
    from prilozh import matcher
    from prilozh import project as P
    from prilozh.analyzer import analyze
    from prilozh.docreader import read_main_document
    from prilozh.indexer import Cache, index_files, scan_sources
    from prilozh.packager import build, plan
    from prilozh.paths import lpp
    deep = tmp_path
    for part in ("ТОО Казсбытгрупп заявление по вновь открывшимся обстоятельствам!!!",
                 "ТОО Казсбытгрупп заявление по вновь открывшимся обстоятельствам!!!",
                 "Отзыв и заседание суда!!!", "Выходная папка для приложения"):
        deep = deep / part
    lpp(deep).mkdir(parents=True)
    assert len(str(deep)) > 200
    proj = P.new_project("Возражение в СМЭС_13.11.2026")
    proj["main_doc"] = {"path": str(case / "Иск.docx")}
    proj["sources"] = [str(case / "Материалы" / "Платежи")]
    proj["output_dir"] = str(deep)
    proj["_path"] = str(P.default_project_path(proj))
    an = analyze(read_main_document(proj["main_doc"]["path"]))
    P.merge_analysis(proj, an)
    proj["parties"] = an.parties
    files, _ = scan_sources(proj["sources"], proj["main_doc"]["path"], str(deep))
    cache = Cache(P.cache_dir_for(Path(proj["_path"])))
    proj["files"] = index_files(files, cache, parties=proj["parties"], workers=1,
                                temp_root=P.service_dir_for(Path(proj["_path"])) / "распаковка")
    matcher.match_all(proj)
    P.save(proj)
    P.save(proj)
    res = build(proj, plan(proj))
    assert res["zips"] and not res["zips"][0]["errors"]
    assert lpp(res["zips"][0]["path"]).exists()


def test_own_program_files_skipped(tmp_path):
    from prilozh.indexer import scan_sources
    src = tmp_path / "дело"
    (src / "Иск_служебное" / "кэш").mkdir(parents=True)
    (src / "Иск_служебное" / "кэш" / "a.txt").write_text("x", encoding="utf-8")
    (src / "Старый пакет").mkdir()
    (src / "Старый пакет" / "00_Опись_приложений.pdf").write_bytes(b"%PDF-1.4")
    (src / "Старый пакет" / "1_Договор.pdf").write_bytes(b"%PDF-1.4")
    (src / "Иск.приложения.json").write_text("{}", encoding="utf-8")
    (src / "Договор.txt").write_text("Договор № 1", encoding="utf-8")
    files, skipped = scan_sources([str(src)], None, None)
    names = {f["name"] for f in files}
    assert names == {"Договор.txt"}
    reasons = " ".join(s["reason"] for s in skipped)
    assert "проекта" in reasons and "служебная" in reasons and "пакет" in reasons


def test_main_document_copy_marked():
    from prilozh.similarity import mark_main_copies
    body = " ".join(f"слово{i} истец требует взыскать сумму долга по договору займа номер {i}" for i in range(80))

    class C:
        def __init__(self, d):
            self.d = d

        def get(self, h):
            return self.d.get(h)

    proj = {"analysis": {"paras": [{"text": body}]},
            "files": {"a": {"kind": "docx", "warnings": []}, "b": {"kind": "pdf", "warnings": []}}}
    cache = C({"a": {"extract": {"pages": [{"text": body[:len(body) * 2 // 3]}]}},
               "b": {"extract": {"pages": [{"text": " ".join(f"акт{i} сверки расчетов между сторонами" for i in range(100))}]}}})
    found = mark_main_copies(proj, cache)
    assert found == ["a"] and proj["files"]["a"]["never"] and not proj["files"]["b"].get("never")
