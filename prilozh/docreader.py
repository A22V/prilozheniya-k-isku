"""Чтение основного документа со структурой: абзацы, разделы, таблицы, сноски, автонумерация,
зачёркнутый / скрытый / удалённый текст (раздел 4.1 ТЗ)."""
from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from .paths import lp
from .textnorm import prepare_text

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W_NS}


def _w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


@dataclass
class Para:
    idx: int
    text: str                      # учитываемый текст (без зачёркнутого, скрытого, удалённого)
    struck: str = ""               # зачёркнутый/удалённый/скрытый текст
    marked: str = ""               # весь текст, зачёркнутое между \ue000 и \ue001
    section: str = ""
    num_label: str = ""            # автонумерация Word («1.», «2.1)»)
    style: str = ""
    in_table: bool = False
    footnote: bool = False
    heading: bool = False
    colored: bool = False

    @property
    def full(self) -> str:
        return (self.num_label + " " + self.text).strip() if self.num_label else self.text


@dataclass
class DocText:
    paras: list[Para] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    warnings: list[dict] = field(default_factory=list)
    source_kind: str = "docx"
    from_ocr: bool = False

    @property
    def text(self) -> str:
        return "\n".join(p.full for p in self.paras)


# --------------------------------------------------------------------------- DOCX

def _on(el) -> bool:
    """Свойство-флаг Word включено (w:strike без val или val=1/true/on)."""
    if el is None:
        return False
    v = el.get(_w("val"))
    return v is None or v.lower() not in ("0", "false", "off", "none")


class _Numbering:
    def __init__(self, zf: zipfile.ZipFile, styles_root):
        self.num_to_abs: dict[str, str] = {}
        self.levels: dict[tuple[str, int], dict] = {}
        self.overrides: dict[tuple[str, int], int] = {}
        self.counters: dict[str, list[int]] = {}
        self.style_num: dict[str, tuple[str, int]] = {}
        try:
            root = etree.fromstring(zf.read("word/numbering.xml"))
        except KeyError:
            root = None
        if root is not None:
            for an in root.findall("w:abstractNum", NS):
                aid = an.get(_w("abstractNumId"))
                for lvl in an.findall("w:lvl", NS):
                    il = int(lvl.get(_w("ilvl"), "0"))
                    fmt = lvl.find("w:numFmt", NS)
                    txt = lvl.find("w:lvlText", NS)
                    start = lvl.find("w:start", NS)
                    self.levels[(aid, il)] = {
                        "fmt": fmt.get(_w("val")) if fmt is not None else "decimal",
                        "text": txt.get(_w("val")) if txt is not None else f"%{il + 1}.",
                        "start": int(start.get(_w("val"))) if start is not None else 1,
                    }
            for num in root.findall("w:num", NS):
                nid = num.get(_w("numId"))
                a = num.find("w:abstractNumId", NS)
                if a is not None:
                    self.num_to_abs[nid] = a.get(_w("val"))
                for ov in num.findall("w:lvlOverride", NS):
                    so = ov.find("w:startOverride", NS)
                    if so is not None:
                        self.overrides[(nid, int(ov.get(_w("ilvl"), "0")))] = int(so.get(_w("val")))
        if styles_root is not None:
            for st in styles_root.findall("w:style", NS):
                np_ = st.find("w:pPr/w:numPr", NS)
                if np_ is not None:
                    nid = np_.find("w:numId", NS)
                    il = np_.find("w:ilvl", NS)
                    if nid is not None:
                        self.style_num[st.get(_w("styleId"))] = (nid.get(_w("val")), int(il.get(_w("val"))) if il is not None else 0)

    @staticmethod
    def _fmt(n: int, fmt: str) -> str:
        if fmt in ("decimal", "decimalZero"):
            return f"{n:02d}" if fmt == "decimalZero" else str(n)
        if fmt == "lowerLetter":
            return "абвгдежзиклмнопрстуфхцчшщэюя"[(n - 1) % 28] if False else chr(ord("a") + (n - 1) % 26)
        if fmt == "upperLetter":
            return chr(ord("A") + (n - 1) % 26)
        if fmt in ("lowerRoman", "upperRoman"):
            vals = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"),
                    (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]
            out, x = "", n
            for v, s in vals:
                while x >= v:
                    out += s
                    x -= v
            return out.lower() if fmt == "lowerRoman" else out
        if fmt == "russianLower":
            return "абвгдежзиклмнопрстуфхцчшщэюя"[(n - 1) % 28]
        if fmt == "russianUpper":
            return "АБВГДЕЖЗИКЛМНОПРСТУФХЦЧШЩЭЮЯ"[(n - 1) % 28]
        if fmt == "bullet" or fmt == "none":
            return ""
        return str(n)

    def label(self, num_id: str, ilvl: int) -> str:
        if not num_id or num_id == "0":
            return ""
        aid = self.num_to_abs.get(num_id)
        if aid is None:
            return ""
        lvl = self.levels.get((aid, ilvl))
        if lvl is None:
            return ""
        key = aid
        cnt = self.counters.setdefault(key, [0] * 9)
        if cnt[ilvl] == 0:
            cnt[ilvl] = self.overrides.get((num_id, ilvl), lvl["start"]) - 1
        cnt[ilvl] += 1
        for deeper in range(ilvl + 1, 9):
            cnt[deeper] = 0
        if lvl["fmt"] == "bullet":
            return "•"
        text = lvl["text"]
        for i in range(ilvl + 1):
            li = self.levels.get((aid, i), {"fmt": "decimal", "start": 1})
            val = cnt[i] if cnt[i] else li.get("start", 1)
            text = text.replace(f"%{i + 1}", self._fmt(val, li["fmt"]))
        return text.strip()


def _para_runs(p, flags: dict) -> tuple[str, str, bool, str]:
    """Текст абзаца: (учитываемый, зачёркнутый/удалённый/скрытый, есть цветной текст, размеченный)."""
    normal: list[str] = []
    struck: list[str] = []
    marked: list[str] = []
    colored = False
    for node in p.iter(_w("r"), _w("fldSimple")):
        if node.tag != _w("r"):
            continue
        # удалённый в режиме рецензирования
        anc = node.getparent()
        deleted = False
        while anc is not None and anc is not p:
            if anc.tag in (_w("del"), _w("moveFrom")):
                deleted = True
                break
            if anc.tag == _w("ins"):
                flags["revisions"] = True
            anc = anc.getparent()
        rpr = node.find("w:rPr", NS)
        strike = hidden = False
        if rpr is not None:
            strike = _on(rpr.find("w:strike", NS)) or _on(rpr.find("w:dstrike", NS))
            hidden = _on(rpr.find("w:vanish", NS)) or _on(rpr.find("w:specVanish", NS))
            col = rpr.find("w:color", NS)
            if col is not None and (col.get(_w("val")) or "auto").lower() not in ("auto", "000000", "000"):
                colored = True
            hl = rpr.find("w:highlight", NS)
            if hl is not None and (hl.get(_w("val")) or "none") != "none":
                colored = True
        buf: list[str] = []
        for ch in node:
            t = ch.tag
            if t in (_w("t"), _w("delText")):
                buf.append(ch.text or "")
            elif t == _w("tab"):
                buf.append("\t")
            elif t in (_w("br"), _w("cr")):
                buf.append("\n")
            elif t == _w("noBreakHyphen"):
                buf.append("-")
            elif t == _w("sym"):
                buf.append("")
        s = "".join(buf)
        if not s:
            continue
        if deleted:
            flags["revisions"] = True
            struck.append(s)
            marked.append("\ue000" + s + "\ue001")
        elif strike or hidden:
            if strike:
                flags["strike"] = True
            if hidden:
                flags["hidden"] = True
            struck.append(s)
            marked.append("\ue000" + s + "\ue001")
        else:
            normal.append(s)
            marked.append(s)
    return "".join(normal), " ".join(x for x in struck if x.strip()), colored, "".join(marked).replace("\ue001\ue000", "")


HEADING_RE = re.compile(r"^\s*(?:[IVXLC]{1,6}|[А-Я])\s*[.)]\s+\S")


def _is_heading(text: str, style: str) -> bool:
    if not text or len(text) > 140:
        return False
    if re.search(r"heading|заголов|title|название", style or "", re.I):
        return True
    if HEADING_RE.match(text):
        return True
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 4 and len(text) <= 90 and sum(c.isupper() for c in letters) / len(letters) > 0.85


def read_docx(path: str | Path) -> DocText:
    zf = zipfile.ZipFile(lp(path))
    try:
        root = etree.fromstring(zf.read("word/document.xml"))
    except KeyError as e:
        raise ValueError("Не найден word/document.xml — файл повреждён или не является документом Word") from e
    try:
        styles_root = etree.fromstring(zf.read("word/styles.xml"))
    except KeyError:
        styles_root = None
    style_names: dict[str, str] = {}
    if styles_root is not None:
        for st in styles_root.findall("w:style", NS):
            nm = st.find("w:name", NS)
            style_names[st.get(_w("styleId"))] = nm.get(_w("val")) if nm is not None else ""
    numbering = _Numbering(zf, styles_root)
    flags: dict = {}
    doc = DocText()
    section = ""
    body = root.find("w:body", NS)

    def handle_p(p, in_table=False, footnote=False):
        nonlocal section
        ppr = p.find("w:pPr", NS)
        style_id = ""
        num_label = ""
        if ppr is not None:
            ps = ppr.find("w:pStyle", NS)
            style_id = ps.get(_w("val")) if ps is not None else ""
            np_ = ppr.find("w:numPr", NS)
            nid, il = None, 0
            if np_ is not None:
                n = np_.find("w:numId", NS)
                i = np_.find("w:ilvl", NS)
                nid = n.get(_w("val")) if n is not None else None
                il = int(i.get(_w("val"))) if i is not None else 0
            elif style_id in numbering.style_num:
                nid, il = numbering.style_num[style_id]
            if nid:
                num_label = numbering.label(nid, il)
        text, struck, colored, marked = _para_runs(p, flags)
        if colored:
            flags["colored"] = True
        style = style_names.get(style_id, style_id)
        para = Para(len(doc.paras), text, struck, marked if struck else "", section,
                    num_label if num_label != "•" else "", style, in_table, footnote, colored=colored)
        if not footnote and not in_table and _is_heading(text.strip(), style):
            para.heading = True
            section = text.strip()[:80]
            para.section = section
        if text.strip() or struck.strip():
            doc.paras.append(para)

    def walk(el, in_table=False):
        for ch in el:
            if ch.tag == _w("p"):
                handle_p(ch, in_table)
            elif ch.tag == _w("tbl"):
                for tr in ch.findall("w:tr", NS):
                    for tc in tr.findall("w:tc", NS):
                        walk(tc, True)
            elif ch.tag in (_w("sdt"),):
                c = ch.find("w:sdtContent", NS)
                if c is not None:
                    walk(c, in_table)
            elif ch.tag in (_w("customXml"), _w("sdtContent")):
                walk(ch, in_table)

    walk(body)
    # сноски
    try:
        fn = etree.fromstring(zf.read("word/footnotes.xml"))
        for f in fn.findall("w:footnote", NS):
            if f.get(_w("type")) in ("separator", "continuationSeparator"):
                continue
            for p in f.iter(_w("p")):
                handle_p(p, footnote=True)
                if doc.paras and doc.paras[-1].footnote:
                    doc.paras[-1].section = "Сноски"
    except KeyError:
        pass
    # примечания (комментарии) — не текст документа, только факт наличия
    try:
        cm = etree.fromstring(zf.read("word/comments.xml"))
        n_comments = len(cm.findall("w:comment", NS))
        if n_comments:
            flags["comments"] = n_comments
    except KeyError:
        pass
    # колонтитулы — для поиска реквизитов файла
    headers = []
    for name in zf.namelist():
        if re.match(r"word/(header|footer)\d*\.xml$", name):
            try:
                hr = etree.fromstring(zf.read(name))
                headers.append(" ".join(t.text or "" for t in hr.iter(_w("t"))))
            except Exception:  # noqa: BLE001
                pass
    doc.meta["headers_footers"] = " ".join(h for h in headers if h.strip())
    # свойства документа
    try:
        core = etree.fromstring(zf.read("docProps/core.xml"))
        for el in core:
            tag = etree.QName(el).localname
            if tag in ("creator", "lastModifiedBy", "title", "created", "modified") and (el.text or "").strip():
                doc.meta[tag] = el.text.strip()
    except KeyError:
        pass
    try:
        app = zf.read("docProps/app.xml").decode("utf-8", "replace")
        m = re.search(r"<Pages>(\d+)</Pages>", app)
        if m:
            doc.meta["pages"] = int(m.group(1))
    except KeyError:
        pass
    doc.meta.update({k: v for k, v in flags.items()})
    if name_is_macro(path):
        doc.meta["macros"] = True
    zf.close()
    return doc


def name_is_macro(path) -> bool:
    return str(path).lower().endswith((".docm", ".xlsm", ".dotm"))


def docx_service_warnings(meta: dict) -> list[dict]:
    w = []
    if meta.get("revisions"):
        w.append({"code": "revisions", "level": "red", "text": "Документ Word содержит непринятые исправления (режим рецензирования)"})
    if meta.get("comments"):
        w.append({"code": "comments", "level": "red", "text": f"Документ Word содержит примечания: {meta['comments']}"})
    if meta.get("strike"):
        w.append({"code": "strike", "level": "yellow", "text": "В документе есть зачёркнутый текст"})
    if meta.get("hidden"):
        w.append({"code": "hidden", "level": "red", "text": "В документе есть скрытый текст"})
    if meta.get("colored"):
        w.append({"code": "colored", "level": "yellow", "text": "В документе есть цветной или выделенный текст"})
    return w


# --------------------------------------------------------------------------- другие форматы

def paras_from_plain(text: str, source_kind: str, from_ocr: bool = False) -> DocText:
    """Разбивка простого текста на абзацы: пустая строка, либо строка, кончающаяся знаком конца предложения."""
    doc = DocText(source_kind=source_kind, from_ocr=from_ocr)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks: list[str] = []
    cur: list[str] = []
    for line in text.split("\n"):
        s = line.rstrip()
        if not s.strip():
            if cur:
                blocks.append("\n".join(cur))
                cur = []
            continue
        starts_item = re.match(r"^\s*(?:\d{1,3}[.)]|[IVXLC]{1,5}\.|[-–—•])\s+", s)
        if cur and starts_item:
            blocks.append("\n".join(cur))
            cur = []
        cur.append(s)
        if re.search(r"[.;:!?»]\s*$", s) and len(s) < 70:
            blocks.append("\n".join(cur))
            cur = []
    if cur:
        blocks.append("\n".join(cur))
    section = ""
    for b in blocks:
        t = b.strip()
        para = Para(len(doc.paras), t, section=section)
        one_line = t.replace("\n", " ")
        if _is_heading(one_line, ""):
            para.heading = True
            section = one_line[:80]
            para.section = section
        doc.paras.append(para)
    return doc


def read_main_document(path: str | Path, ocr_progress=None) -> DocText:
    """Основной документ любого поддерживаемого формата → DocText."""
    from . import extract
    p = Path(path)
    kind = extract.detect_kind(p)
    if kind == "docx":
        doc = read_docx(p)
        doc.source_kind = "docx"
        doc.warnings = docx_service_warnings(doc.meta)
        return doc
    if kind in ("doc", "rtf_word"):
        conv = extract.convert_to_docx(p)
        if conv:
            doc = read_docx(conv)
            doc.source_kind = kind
            doc.warnings = docx_service_warnings(doc.meta)
            return doc
    ft = extract.extract_file(p, mode="full", progress=ocr_progress)
    pages = ft.get("pages", [])
    text = "\n\n".join(pg.get("text", "") for pg in pages)
    from_ocr = any(pg.get("source") == "ocr" for pg in pages)
    doc = paras_from_plain(text, kind, from_ocr)
    doc.meta.update(ft.get("meta", {}))
    doc.warnings = list(ft.get("warnings", []))
    if from_ocr:
        doc.warnings.append({"code": "main_ocr", "level": "yellow",
                             "text": "Основной документ — скан: реквизиты получены распознаванием, проверьте их"})
    return doc


def prepared(p: Para) -> str:
    return prepare_text(p.text)
