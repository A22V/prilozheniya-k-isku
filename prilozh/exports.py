"""Экспорт хронологии документов в Excel и Word (раздел 4.8)."""
from __future__ import annotations

from pathlib import Path

from .analyzer import chronology
from .dates import iso_to_ru

HEAD = ["Дата", "Документ", "Автор → адресат", "Краткое содержание", "Где в тексте", "Приложение №", "Файл"]


def chronology_rows(project: dict) -> list[list[str]]:
    files = project.get("files", {})
    rows = []
    for d in chronology(project.get("registry", [])):
        if d["status"] == "excluded":
            continue
        date = iso_to_ru(d.get("date", "")) or ""
        if not date:
            for b in d.get("files", []):
                fd = (files.get(b["target"].split("#")[0], {}).get("req") or {}).get("date")
                if fd:
                    date = iso_to_ru(fd) + " (дата из файла)"
                    break
        who = " → ".join(x for x in (d.get("author", ""), d.get("addressee", "")) if x)
        where = ", ".join(sorted({(m.get("section") or "")[:40] + f" (абз. {m['para'] + 1})" for m in d.get("mentions", []) if not m.get("in_list")}))[:300]
        fnames = []
        for b in d.get("files", []):
            rec = files.get(b["target"].split("#")[0])
            if rec:
                fnames.append(rec.get("name", ""))
        status = {"absent": " [упомянут как отсутствующий]"}.get(d["status"], "")
        rows.append([date, d["title"] + status, who, d.get("summary", ""), where, ", ".join(map(str, d.get("list_items", []))), "; ".join(fnames)])
    return rows


def chronology_xlsx(project: dict, path: Path) -> Path:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Хронология"
    ws.append(HEAD)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="E8ECF4")
    for r in chronology_rows(project):
        ws.append(r)
    widths = [14, 50, 22, 70, 30, 12, 40]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(path)
    return path


def chronology_docx(project: dict, path: Path) -> Path:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm, Pt
    doc = Document()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = sec.page_height, sec.page_width
    sec.left_margin = sec.right_margin = Cm(1.5)
    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"
    st.font.size = Pt(10)
    p = doc.add_paragraph()
    r = p.add_run("Хронология документов")
    r.bold = True
    r.font.size = Pt(14)
    t = doc.add_table(rows=1, cols=len(HEAD))
    t.style = "Table Grid"
    for c, h in zip(t.rows[0].cells, HEAD):
        c.text = h
        c.paragraphs[0].runs[0].bold = True
    for row in chronology_rows(project):
        cells = t.add_row().cells
        for c, v in zip(cells, row):
            c.text = v
    doc.save(str(path))
    return path
