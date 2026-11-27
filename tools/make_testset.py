"""Генератор обезличенного тестового дела с ловушками (раздел 15 ТЗ).

Создаёт: <out>/Иск.docx и <out>/Материалы/… (~80 файлов).
Запуск: python tools/make_testset.py <папка>
"""
from __future__ import annotations

import io
import os
import random
import shutil
import sys
import zipfile
from email.message import EmailMessage
from pathlib import Path

import pymupdf as fitz
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FONT = str(ROOT / "assets" / "fonts" / "LiberationSerif-Regular.ttf")
FONT_B = str(ROOT / "assets" / "fonts" / "LiberationSerif-Bold.ttf")
FONT_S = str(ROOT / "assets" / "fonts" / "LiberationSans-Regular.ttf")
random.seed(7)

ALFA = "ТОО «Альфа Строй»"
BETA = "АО «Бета Энерго»"
ALFA_HEAD = "ТОО «АЛЬФА СТРОЙ»\nБИН 120340012345\nг. Алматы, пр. Абая, 10"
BETA_HEAD = "АО «БЕТА ЭНЕРГО»\nБИН 990440001122\nг. Астана, ул. Кенесары, 5"
LOREM = ("Настоящим сообщаем следующее. Стороны договорились исполнять обязательства надлежащим образом и в срок. "
         "Просим принять к сведению изложенное и обеспечить исполнение. ")


# ----------------------------------------------------------------------------- PDF с текстом

def text_pdf(path: Path, pages: list[str], header_right: str | None = None, signed: bool = False) -> None:
    doc = fitz.open()
    for i, body in enumerate(pages):
        page = doc.new_page(width=595, height=842)
        page.insert_font(fontname="lib", fontfile=FONT)
        rect = fitz.Rect(60, 50, 540, 800)
        page.insert_textbox(rect, body, fontname="lib", fontsize=11.5, lineheight=1.25)
        if len(pages) > 1:
            page.insert_text((280, 820), f"стр. {i + 1} из {len(pages)}", fontname="lib", fontsize=9)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    doc.close()
    if signed:
        # имитация подписанного PDF: словарь подписи с /ByteRange (для проверки защиты файлов с ЭЦП)
        data = path.read_bytes()
        idx = data.rfind(b"%%EOF")
        sig = (b"\n99 0 obj\n<< /Type /Sig /Filter /Adobe.PPKLite /SubFilter /ETSI.CAdES.detached "
               b"/ByteRange [0 100 200 300] /Contents <00> >>\nendobj\n")
        path.write_bytes(data[:idx] + sig + data[idx:])


# ----------------------------------------------------------------------------- «сканы»

def render_page_image(text: str, w: int = 1240, h: int = 1754, font_size: int = 26, hand: list[tuple[str, int, int]] | None = None,
                      columns: tuple[str, str] | None = None, footer: str | None = None) -> Image.Image:
    img = Image.new("L", (w, h), 250)
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT, font_size)
    if columns:
        x0s = [70, w // 2 + 30]
        for col, x0 in zip(columns, x0s):
            y = 90
            for line in col.split("\n"):
                for chunk in _wrap(line, 34):
                    d.text((x0, y), chunk, fill=20, font=f)
                    y += int(font_size * 1.45)
        d.line([(w // 2, 80), (w // 2, h - 120)], fill=200, width=1)
    else:
        y = 90
        for line in text.split("\n"):
            for chunk in _wrap(line, 70):
                d.text((90, y), chunk, fill=15, font=f)
                y += int(font_size * 1.45)
    if hand:
        hf = ImageFont.truetype(str(ROOT / "assets" / "fonts" / "LiberationSans-Regular.ttf"), 34)
        for s, x, y in hand:
            tmp = Image.new("L", (520, 60), 0)
            ImageDraw.Draw(tmp).text((5, 5), s, fill=255, font=hf)
            tmp = tmp.rotate(4, expand=True)
            img.paste(30, (x, y), tmp)
    if footer:
        d.text((w // 2 - 80, h - 70), footer, fill=40, font=ImageFont.truetype(FONT, 20))
    # подпись — «росчерк»
    d.line([(800, h - 260), (860, h - 300), (900, h - 250), (980, h - 310)], fill=40, width=3)
    return img


def _wrap(line: str, n: int) -> list[str]:
    if len(line) <= n:
        return [line]
    out, cur = [], ""
    for wd in line.split(" "):
        if len(cur) + len(wd) + 1 > n:
            out.append(cur)
            cur = wd
        else:
            cur = (cur + " " + wd).strip()
    if cur:
        out.append(cur)
    return out


def scanify(img: Image.Image, angle: float = 0.6, noise: int = 10) -> Image.Image:
    img = img.rotate(angle, resample=Image.BICUBIC, expand=False, fillcolor=245)
    px = img.load()
    for _ in range(img.width * img.height // 400):
        x, y = random.randrange(img.width), random.randrange(img.height)
        px[x, y] = max(0, min(255, px[x, y] + random.randint(-noise * 6, noise * 2)))
    return img.filter(ImageFilter.GaussianBlur(0.6))


def scan_pdf(path: Path, pages: list[Image.Image]) -> None:
    import img2pdf
    bufs = []
    for im in pages:
        b = io.BytesIO()
        im.convert("L").save(b, "JPEG", quality=70, dpi=(150, 150))
        bufs.append(b.getvalue())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(img2pdf.convert(bufs))


def photo_jpg(path: Path, img: Image.Image, exif_orientation: int = 1, date: str = "2025:11:19 10:15:30",
              perspective: bool = False) -> None:
    im = img.convert("RGB")
    if perspective:
        # лист на столе под углом
        bg = Image.new("RGB", (im.width + 300, im.height + 300), (120, 90, 60))
        bg.paste(im, (150, 150))
        w, h = bg.size
        coeffs = _persp_coeffs([(0, 0), (w, 0), (w, h), (0, h)], [(60, 40), (w - 20, 0), (w - 90, h - 10), (0, h - 60)])
        im = bg.transform((w, h), Image.PERSPECTIVE, coeffs, Image.BICUBIC)
        im = Image.eval(im, lambda v: int(v * 0.75))  # темнее — «тень»
    if exif_orientation == 6:
        im = im.rotate(90, expand=True)   # повернуто: EXIF говорит повернуть обратно
    exif = Image.Exif()
    exif[274] = exif_orientation
    exif[306] = date
    exif.get_ifd(0x8769)[36867] = date
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "JPEG", quality=82, exif=exif)


def _persp_coeffs(pa, pb):
    import numpy as np
    matrix = []
    for p1, p2 in zip(pa, pb):
        matrix.append([p1[0], p1[1], 1, 0, 0, 0, -p2[0] * p1[0], -p2[0] * p1[1]])
        matrix.append([0, 0, 0, p1[0], p1[1], 1, -p2[1] * p1[0], -p2[1] * p1[1]])
    A = np.array(matrix, dtype=float)
    B = np.array(pb).reshape(8)
    res = np.linalg.solve(A, B)
    return list(res)


# ----------------------------------------------------------------------------- Word

def add_strike(par, text):
    r = par.add_run(text)
    r.font.strike = True
    return r


def add_deleted(par, text, author="Юрист"):
    d = OxmlElement("w:del")
    d.set(qn("w:id"), "901")
    d.set(qn("w:author"), author)
    d.set(qn("w:date"), "2026-11-20T10:00:00Z")
    r = OxmlElement("w:r")
    t = OxmlElement("w:delText")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    r.append(t)
    d.append(r)
    par._p.append(d)


def add_comment_part(docx_path: Path, comment: str) -> None:
    """Добавить примечание Word (comments.xml) в готовый docx."""
    tmp = docx_path.with_suffix(".tmp")
    with zipfile.ZipFile(docx_path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                data = data.replace(b"</Types>", b'<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/></Types>')
            if item.filename == "word/_rels/document.xml.rels":
                data = data.replace(b"</Relationships>", b'<Relationship Id="rIdC1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="comments.xml"/></Relationships>')
            zout.writestr(item, data)
        zout.writestr("word/comments.xml", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:comment w:id="0" w:author="Юрист" w:date="2026-11-20T10:00:00Z"><w:p><w:r><w:t>'
            + comment + '</w:t></w:r></w:p></w:comment></w:comments>').encode("utf-8"))
    tmp.replace(docx_path)


def numbered_list(doc, items: list[str]):
    """Автонумерованный список Word (numbering.xml)."""
    numbering = doc.part.numbering_part.numbering_definitions._numbering
    abs_id = 77
    an = OxmlElement("w:abstractNum")
    an.set(qn("w:abstractNumId"), str(abs_id))
    lvl = OxmlElement("w:lvl")
    lvl.set(qn("w:ilvl"), "0")
    for tag, val in (("w:start", "1"), ("w:numFmt", "decimal"), ("w:lvlText", "%1.")):
        e = OxmlElement(tag)
        e.set(qn("w:val"), val)
        lvl.append(e)
    an.append(lvl)
    numbering.insert(0, an)
    num = OxmlElement("w:num")
    num.set(qn("w:numId"), "77")
    a = OxmlElement("w:abstractNumId")
    a.set(qn("w:val"), str(abs_id))
    num.append(a)
    numbering.append(num)
    for it in items:
        p = doc.add_paragraph()
        pPr = p._p.get_or_add_pPr()
        numPr = OxmlElement("w:numPr")
        il = OxmlElement("w:ilvl")
        il.set(qn("w:val"), "0")
        ni = OxmlElement("w:numId")
        ni.set(qn("w:val"), "77")
        numPr.append(il)
        numPr.append(ni)
        pPr.append(numPr)
        p.add_run(it)


def add_footnote_xml(docx_path: Path, text: str) -> None:
    tmp = docx_path.with_suffix(".tmp")
    with zipfile.ZipFile(docx_path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml" and b"footnotes" not in data:
                data = data.replace(b"</Types>", b'<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/></Types>')
            if item.filename == "word/_rels/document.xml.rels" and b"footnotes" not in data:
                data = data.replace(b"</Relationships>", b'<Relationship Id="rIdF1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/></Relationships>')
            if item.filename != "word/footnotes.xml":
                zout.writestr(item, data)
        zout.writestr("word/footnotes.xml", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
            '<w:footnote w:id="1"><w:p><w:r><w:t xml:space="preserve">' + text + '</w:t></w:r></w:p></w:footnote></w:footnotes>').encode("utf-8"))
    tmp.replace(docx_path)


LIST_ITEMS = [
    "Квитанция об оплате государственной пошлины от 25.11.2026 г.",
    "Доверенность представителя № 15 от 02.01.2026 г.",
    "Устав ТОО «Альфа Строй»",
    "Справка о государственной регистрации юридического лица ТОО «Альфа Строй»",
    "Договор займа № 45-12/24 от 15.03.2024 г.",
    "Дополнительные соглашения № 1–3 к Договору займа",
    "Платежные поручения № 101, 102, 103 от 20.03.2024 г.",
    "Письмо исх. № 93 от 10.08.2025 г. (вх. № 15-18-25/265 от 12.08.2025 г.)",
    "Письмо № 16-01-25/456 от 07.10.2025 г.",
    "Претензии № 701 от 01.09.2025 г., № 708 от 15.09.2025 г. и № 744 от 01.10.2025 г.",
    "Ответ № 18 от 20.09.2025 г.",
    "Письмо Истца № 123 от 05.06.2024 г.",
    "Письмо Ответчика № 123 от 11.11.2025 г.",
    "Договор подряда № 07/03-ДГП от 07.03.2025 г.",
    "Акт осмотра от 19.11.2025 г.",
    "Договор поставки № 12 от 27.07.2024 г.",
    "Договор аренды № 5/А от 01.02.2025 г.",
    "Согласие прокурора № 2-04-25 от 01.02.2025 г.",
    "Акт сверки взаимных расчетов от 30.09.2025 г. на 3 л.",
    "Платежные поручения о возврате займа (6 шт.)",
    "Расчет задолженности",
    "Письмо № 321 от 03.03.2025 г.",
    "Фотоматериалы (4 фото)",
    "Письмо № 600 от 01.08.2025 г.",
    "Копия электронного письма от 14.10.2025 г.",
]


def make_claim(path: Path) -> None:
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"
    st.font.size = Pt(12)
    for line in ["В Специализированный межрайонный экономический суд г. Алматы", "",
                 "Истец: ТОО «Альфа Строй», БИН 120340012345, г. Алматы, пр. Абая, 10",
                 "Ответчик: АО «Бета Энерго», БИН 990440001122, г. Астана, ул. Кенесары, 5",
                 "Цена иска: 125 000 000 тенге"]:
        p = doc.add_paragraph(line)
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    t = doc.add_paragraph("ИСКОВОЕ ЗАЯВЛЕНИЕ")
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("о взыскании задолженности по договору займа").alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("I. Обстоятельства дела")
    paras = [
        "Между ТОО «Альфа Строй» (далее — Истец) и АО «Бета Энерго» (далее — Ответчик) заключен Договор займа № 45-12/24 от 15.03.2024 г. (далее — Договор займа), по условиям которого Истец предоставил Ответчику заем в размере 100 000 000 тенге.",
        "Дополнительными соглашениями № 1–3 к Договору займа стороны изменили график погашения.",
        "Истец перечислил сумму займа платежными поручениями № 101, 102, 103 от 20.03.2024 (приложение № 7 к иску), что подтверждается выпиской банка.",
        "Согласно пункту 4.2 Договора займа Ответчик обязан возвратить заем до 31.12.2024 г. Однако в нарушение условий Договора займа заем не возвращен.",
        "Письмом исх. № 93 от 10.08.2025 (вх. № 15-18-25/265 от 12.08.2025) Ответчик признал задолженность в полном объеме.",
        "Истец направил Ответчику претензии № 701 от 01.09.2025 (приложение № 9 к иску), № 708 от 15.09.2025 и № 744 от 01.10.2025 с требованием о досрочном возврате займа.",
        "Ответом № 18 от 20.09.2025 на претензию № 701 Ответчик просил отсрочку. Письмом № 16-01-\n25/456 от 07.10.\n2025 Ответчик окончательно отказал в возврате.",
        "Ранее письмом Истца № 123 от 05.06.2024 Ответчику было предложено согласовать график. Письмо Ответчика № 123 от 11.11.2025 содержит повторный отказ.",
        "Кроме того, между сторонами заключен Договор подряда № 07/03-ДГП от 07.03.2025 г., работы по которому приняты актом осмотра от 19.11.2025, а также Договор поставки № 12 от 27.07.2024 г. и Договор аренды № 5/А от 01.02.2025 г.",
        "Акт ввода объекта в эксплуатацию от 01.12.2025 Ответчиком не представлен.",
        "Письмом № 600 от 01.08.2025 в ответ на письмо № 93 от 10.08.2025 Истец сообщил о готовности к переговорам.",
        "Задолженность подтверждается актом сверки взаимных расчетов от 30.09.2025 и расчетом задолженности. Возврат части займа произведен по 6 платежным поручениям.",
        "Электронным письмом от 14.10.2025 Ответчик подтвердил получение претензий. Также получено согласие прокурора № 2-04-25 от 01.02.2025.",
    ]
    for i, t in enumerate(paras, 1):
        doc.add_paragraph(f"{i}. {t}")
    p = doc.add_paragraph("14. Довод о письме ")
    add_strike(p, "№ 999 от 01.01.2025")
    p.add_run(" исключен. Ранее упомянутый ")
    add_deleted(p, "акт № 77 от 02.02.2025")
    p.add_run(" не относится к делу.")
    doc.add_paragraph("II. Правовое обоснование")
    doc.add_paragraph("В соответствии со статьями 272, 273, 722 Гражданского кодекса Республики Казахстан, Законом Республики Казахстан от 13 июля 1999 года № 416-I и нормативным постановлением Верховного Суда Республики Казахстан от 29.06.2017 № 6, а также Постановлением Правительства Республики Казахстан от 12.12.2012 № 1570 заемщик обязан возвратить заем.")
    doc.add_paragraph("На основании изложенного, руководствуясь статьями 148, 149, 150 ГПК РК,")
    doc.add_paragraph("ПРОШУ СУД:")
    doc.add_paragraph("Взыскать с Ответчика в пользу Истца 125 000 000 тенге.")
    doc.add_paragraph("Приложение:")
    numbered_list(doc, LIST_ITEMS)
    doc.add_paragraph("Представитель ТОО «Альфа Строй» по доверенности ___________ А. Юристов")
    doc.add_paragraph("«26» ноября 2026 г.")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    add_footnote_xml(path, "См. также письмо № 321 от 03.03.2025 г.")


def letter(head: str, num: str, date: str, to: str, body: str, title: str = "") -> str:
    return f"{head}\n\nИсх. № {num} от {date} г.\n\n{to}\n\n{title}\n\n{body}\n\nГенеральный директор ____________"


def docx_file(path: Path, paragraphs: list[str], comment: str | None = None, revision: str | None = None) -> None:
    d = Document()
    for t in paragraphs:
        d.add_paragraph(t)
    if revision:
        p = d.add_paragraph("Исправление: ")
        add_deleted(p, revision)
    path.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(path))
    if comment:
        add_comment_part(path, comment)


def make_materials(base: Path) -> None:
    M = base / "Материалы"
    if M.exists():
        shutil.rmtree(M)
    k = M / "Переписка"
    dog = M / "Договоры и ДС"
    pl = M / "Платежи"
    sc = M / "Сканы с телефона"
    pr = M / "Прочее"
    # 1. Договор займа: PDF + Word-версия
    loan = [f"ДОГОВОР ЗАЙМА № 45-12/24\n\nг. Алматы «15» марта 2024 г.\n\n{ALFA} (Займодатель) и {BETA} (Заемщик) заключили настоящий договор.\n\n1. Предмет договора\n1.1. Займодатель передает Заемщику 100 000 000 тенге.\n1.2. Заемщик возвращает заем до 31.12.2024.\n2. Порядок расчетов\n2.1. Перечисление на счет KZ12345678901234567890.",
            "3. Ответственность сторон\n3.1. За просрочку возврата займа Заемщик уплачивает пеню.\n4. Прочие условия\n4.1. Договор вступает в силу с момента подписания.\n4.2. Заемщик обязан возвратить заем.\n4.3. Споры рассматриваются в СМЭС г. Алматы.",
            "5. Реквизиты и подписи сторон\nЗаймодатель: ТОО «Альфа Строй», БИН 120340012345\nЗаемщик: АО «Бета Энерго», БИН 990440001122\n\nПодписи сторон"]
    text_pdf(dog / "Договор займа 45-12-24 (подписанный скан).pdf", loan)
    docx_file(dog / "Договор займа проект.docx", [x for p in loan for x in p.split("\n")])
    # 2. ДС № 1–3: ДС 1 и 3 — PDF, ДС 2 — скан
    for n, dd in ((1, "10.06.2024"), (3, "15.12.2024")):
        text_pdf(dog / f"ДС_{n}.pdf", [f"ДОПОЛНИТЕЛЬНОЕ СОГЛАШЕНИЕ № {n}\nк Договору займа № 45-12/24 от 15.03.2024 г.\n\nг. Алматы {dd} г.\n\nСтороны договорились изменить график погашения.\n{LOREM}"])
    scan_pdf(dog / "Скан_0003.pdf", [scanify(render_page_image(
        "ДОПОЛНИТЕЛЬНОЕ СОГЛАШЕНИЕ № 2\nк Договору займа № 45-12/24 от 15.03.2024 г.\n\nг. Алматы 01.09.2024 г.\n\nСтороны договорились продлить срок возврата займа.\nПодписи сторон"))])
    # 3. Договор подряда — многостраничный скан с пропущенным листом (стр. 3 из 4 отсутствует)
    pages = []
    texts = ["ДОГОВОР ПОДРЯДА № 07/03-ДГП\nг. Алматы 07.03.2025 г.\n\nТОО «Альфа Строй» (Подрядчик) и АО «Бета Энерго» (Заказчик)\nзаключили настоящий договор о нижеследующем:\n1. Предмет договора\n1.1. Подрядчик выполняет работы по реконструкции подстанции.\n1.2. Сроки выполнения работ: с 10.03.2025 по 30.10.2025.\n2. Стоимость работ\n2.1. Стоимость работ составляет 50 000 000 тенге.\n2.2. Оплата производится в течение 30 дней с даты подписания акта.",
             "3. Обязанности сторон\n3.1. Подрядчик обязан выполнить работы качественно.\n3.2. Заказчик обязан принять работы.\n4. Приемка работ\n4.1. Приемка оформляется актом осмотра.\n4.2. Заказчик рассматривает акт в течение 5 дней.",
             "5. Ответственность\n5.1. Неустойка составляет 0,1% за день.\n6. Форс-мажор\n6.1. Стороны освобождаются от ответственности.",
             "7. Разрешение споров\n7.1. Споры разрешаются в суде.\n8. Реквизиты сторон\nПодрядчик: ТОО «Альфа Строй»\nЗаказчик: АО «Бета Энерго»"]
    for i, t in enumerate(texts):
        if i == 2:
            continue   # ловушка: пропущен лист 3
        pages.append(scanify(render_page_image(t, footer=f"стр. {i + 1} из 4"), angle=0.4 + i * 0.2))
    scan_pdf(dog / "Подряд ДГП 07-03.pdf", pages)
    # 4. Договор поставки — ловушка: в иске 27.07.2024, в файле 27.11.2024
    text_pdf(dog / "Поставка.pdf", [f"ДОГОВОР ПОСТАВКИ № 12\nг. Алматы 27.11.2024 г.\n\n{ALFA} (Покупатель) и {BETA} (Поставщик)\n{LOREM}"])
    # 5. Двуязычный договор аренды в две колонки с рукописной датой
    kz = "ЖАЛҒА АЛУ ШАРТЫ № 5/А\nАлматы қ.\n\n«Альфа Строй» ЖШС мен\n«Бета Энерго» АҚ\nосы шартты жасасты.\n1. Шарттың мәні\n1.1. Жалға беруші үй-жайды\nуақытша пайдалануға береді.\nҚұрылыс жұмыстары үшін\nқойма ғимараты беріледі."
    ru = "ДОГОВОР АРЕНДЫ № 5/А\nг. Алматы\n\nТОО «Альфа Строй» и\nАО «Бета Энерго»\nзаключили настоящий договор.\n1. Предмет договора\n1.1. Арендодатель передает\nпомещение во временное\nпользование для хранения\nстроительных материалов."
    img = render_page_image("", columns=(kz, ru), hand=[("01.02.2025", 860, 175)])
    photo_jpg(sc / "IMG_20250201_101530.jpg", scanify(img, 0.3), date="2025:02:01 10:15:30")
    # 6. Согласие прокурора — подписан ЭЦП
    text_pdf(pr / "Согласие прокурора.pdf", ["ПРОКУРАТУРА Г. АЛМАТЫ\n\nСОГЛАСИЕ ПРОКУРОРА № 2-04-25\nот 01.02.2025 г.\n\nПрокуратура согласна на предъявление иска.\nПрокурор ____________"], signed=True)
    (pr / "Согласие прокурора.pdf.cms").write_bytes(b"0\x82\x01\x00fake-cms-signature")
    # 7. Письма
    text_pdf(k / "Письмо Бета 93.pdf", [letter(BETA_HEAD, "93", "10.08.2025", "Генеральному директору\nТОО «Альфа Строй»", "Настоящим АО «Бета Энерго» признает задолженность по Договору займа № 45-12/24 от 15.03.2024 г. в полном объеме.\n\nВх. № 15-18-25/265 от 12.08.2025", "")])
    text_pdf(k / "Ответ на претензии.pdf", [letter(BETA_HEAD, "16-01-25/456", "07.10.2025", "ТОО «Альфа Строй»", "На Ваши претензии № 701 от 01.09.2025 г., № 708 от 15.09.2025 г. сообщаем об отказе в досрочном возврате займа.")])
    text_pdf(k / "Ответ 18.pdf", [letter(BETA_HEAD, "18", "20.09.2025", "ТОО «Альфа Строй»", "На Вашу претензию № 701 от 01.09.2025 г. просим предоставить отсрочку до 31.12.2025.")])
    # одинаковый номер 123 у разных сторон и лет
    text_pdf(k / "Альфа 123.pdf", [letter(ALFA_HEAD, "123", "05.06.2024", "АО «Бета Энерго»", "Предлагаем согласовать график погашения займа по Договору займа № 45-12/24.")])
    text_pdf(k / "Бета 123.pdf", [letter(BETA_HEAD, "123", "11.11.2025", "ТОО «Альфа Строй»", "Повторно сообщаем об отказе в возврате займа.")])
    text_pdf(k / "Письмо 321.pdf", [letter(ALFA_HEAD, "321", "03.03.2025", "АО «Бета Энерго»", "Направляем акт сверки для подписания.")])
    text_pdf(k / "Письмо 600.pdf", [letter(ALFA_HEAD, "600", "01.08.2025", "АО «Бета Энерго»", "Сообщаем о готовности к переговорам. На Ваш № 93 от 10.08.2025.")])
    # претензии: 701 и 708 — отдельные PDF, 744 — в общем скане вместе с другим письмом
    for n, dd in (("701", "01.09.2025"), ("708", "15.09.2025")):
        text_pdf(k / "Претензии" / f"Претензия {n}.pdf", [f"{ALFA_HEAD}\n\nИсх. № {n} от {dd} г.\n\nАО «Бета Энерго»\n\nПРЕТЕНЗИЯ\n\nТребуем досрочно возвратить заем по Договору займа № 45-12/24 от 15.03.2024 г. в сумме 100 000 000 тенге."])
    pages = [scanify(render_page_image(f"{ALFA_HEAD}\n\nИсх. № 744 от 01.10.2025 г.\n\nАО «Бета Энерго»\n\nПРЕТЕНЗИЯ\n\nТребуем досрочно возвратить заем о досрочном возврате.")),
             scanify(render_page_image(f"{ALFA_HEAD}\n\nИсх. № 750 от 05.10.2025 г.\n\nАО «Бета Энерго»\n\nО направлении документов\n\nНаправляем копии платежных документов."))]
    scan_pdf(k / "Претензии" / "Общий скан писем.pdf", pages)
    # письмо из зачёркнутого текста — файл есть, но в иске ссылка зачёркнута
    text_pdf(k / "Письмо 999.pdf", [letter(ALFA_HEAD, "999", "01.01.2025", "АО «Бета Энерго»", "Старое письмо.")])
    # электронное письмо с вложением
    msg = EmailMessage()
    msg["From"] = "info@beta-energo.kz"
    msg["To"] = "law@alfa-stroy.kz"
    msg["Subject"] = "Получение претензий"
    msg["Date"] = "Tue, 14 Oct 2025 11:20:00 +0500"
    msg.set_content("Подтверждаем получение претензий № 701, № 708 и № 744.\nАО «Бета Энерго»")
    att = io.BytesIO()
    fdoc = fitz.open()
    pg = fdoc.new_page()
    pg.insert_font(fontname="lib", fontfile=FONT)
    pg.insert_textbox(fitz.Rect(50, 50, 550, 800), "Реестр полученной корреспонденции\nвх. № 1001 от 14.10.2025", fontname="lib", fontsize=12)
    msg.add_attachment(fdoc.tobytes(), maintype="application", subtype="pdf", filename="Реестр.pdf")
    (k / "Email 14.10.2025.eml").write_bytes(bytes(msg))
    # 8. Платежи: 101–103 — один скан; возвраты: 5 из 6 (ловушка «по 6 платежным поручениям»)
    for n in (101, 102, 103):
        text_pdf(pl / f"pp_{n}.pdf", [f"ПЛАТЕЖНОЕ ПОРУЧЕНИЕ № {n}\nДата 20.03.2024\n\nОтправитель: ТОО «Альфа Строй» БИН 120340012345\nБенефициар: АО «Бета Энерго» БИН 990440001122\nСумма: 33 333 333,00\nНазначение платежа: предоставление займа по договору № 45-12/24 от 15.03.2024"])
    for i, n in enumerate((2001, 2002, 2003, 2004, 2005)):
        text_pdf(pl / "Возвраты" / f"Платежка {n}.pdf", [f"ПЛАТЕЖНОЕ ПОРУЧЕНИЕ № {n}\nДата {10 + i:02d}.04.2025\n\nОтправитель: АО «Бета Энерго» БИН 990440001122\nБенефициар: ТОО «Альфа Строй»\nСумма: 1 000 000,00\nНазначение платежа: частичный возврат займа по договору № 45-12/24"])
    # 9. Госпошлина, доверенность, устав, справка
    text_pdf(pr / "Госпошлина.pdf", ["КВИТАНЦИЯ ОБ ОПЛАТЕ\nГОСУДАРСТВЕННОЙ ПОШЛИНЫ\n\nДата: 25.11.2026\nПлательщик: ТОО «Альфа Строй»\nСумма: 3 750 000 тенге\nКБК 108126"])
    text_pdf(pr / "Доверенность 15.pdf", [f"ДОВЕРЕННОСТЬ № 15\nг. Алматы 02.01.2026 г.\n\n{ALFA} уполномочивает Юристова А.А. представлять интересы в суде."])
    text_pdf(pr / "Устав Альфа.pdf", ["УСТАВ\nТоварищества с ограниченной ответственностью\n«Альфа Строй»\n\nУтвержден решением единственного участника\n\n1. Общие положения", "2. Цели деятельности\n3. Органы управления"])
    text_pdf(pr / "Справка о регистрации.pdf", ["СПРАВКА О ГОСУДАРСТВЕННОЙ РЕГИСТРАЦИИ ЮРИДИЧЕСКОГО ЛИЦА\n\nНаименование: ТОО «Альфа Строй»\nБИН 120340012345\nДата первичной регистрации: 12.03.2012"])
    # 10. Акт осмотра — фото листа под углом, EXIF-поворот
    photo_jpg(sc / "IMG_20251119_101530.jpg", render_page_image("АКТ ОСМОТРА\nвыполненных работ\nг. Алматы 19.11.2025 г.\n\nКомиссия в составе представителей сторон\nосмотрела выполненные работы по Договору подряда\n№ 07/03-ДГП от 07.03.2025.\nЗамечаний нет."),
              exif_orientation=6, perspective=True)
    # 11. Акт сверки — три фото по страницам (одна перепутана по времени)
    for i, (t, tm) in enumerate([("АКТ СВЕРКИ ВЗАИМНЫХ РАСЧЕТОВ\nна 30.09.2025 г.\nмежду ТОО «Альфа Строй» и АО «Бета Энерго»\n\nСальдо начальное: 0\nПредоставлен заем: 100 000 000", "10:01:00"),
                                 ("Возвращено: 5 000 000\nСальдо конечное: 95 000 000\nПо данным Альфа Строй", "10:03:00"),
                                 ("Подписи сторон:\nот ТОО «Альфа Строй» ______\nот АО «Бета Энерго» ______", "10:02:00")]):
        photo_jpg(sc / "Акт сверки" / f"photo_{i + 1}.jpg", render_page_image(t, footer=f"- {i + 1} -"), date=f"2025:10:01 {tm}")
    # 12. Расчёт задолженности — Excel
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Расчет"
    ws.append(["РАСЧЕТ ЗАДОЛЖЕННОСТИ по Договору займа № 45-12/24 от 15.03.2024"])
    ws.append(["Основной долг", 95000000])
    ws.append(["Пеня", 30000000])
    ws.append(["Итого", 125000000])
    pr.mkdir(parents=True, exist_ok=True)
    wb.save(pr / "Расчет задолженности.xlsx")
    # 13. Фотоматериалы — 4 фото объекта
    for i in range(4):
        im = Image.new("RGB", (800, 600), (90 + i * 20, 120, 150))
        ImageDraw.Draw(im).rectangle([100, 100, 600, 400], outline=(250, 250, 250), width=8)
        photo_jpg(M / "Фото объекта" / f"DSC0{i + 101}.jpg", im, date=f"2025:11:19 12:0{i}:00")
    # 14. Ловушки служебных файлов
    docx_file(pr / "Черновик письма внутренний.docx", ["Черновик. Не направлять.", "Исх. № 777 от 01.11.2025", "Текст письма для согласования с руководством."],
              comment="Проверить позицию перед отправкой", revision="старая редакция")
    (pr / "Thumbs.db").write_bytes(b"\x00" * 64)
    (pr / "desktop.ini").write_text("[.ShellClassInfo]", encoding="utf-8")
    (pr / "~$Иск.docx").write_bytes(b"\x00" * 162)
    (pr / "Ярлык на папку.lnk").write_bytes(b"L\x00\x00\x00\x01\x14\x02\x00" + b"\x00" * 64)
    (pr / "Пустой.pdf").write_bytes(b"")
    (pr / "Битый.pdf").write_bytes(b"%PDF-1.7\n1 0 obj << /Type /Catalog")
    # PDF с расширением .jpg
    shutil.copy(pr / "Доверенность 15.pdf", pr / "Доверенность_копия_странное_расширение.jpg")
    # точный дубликат под другим именем
    shutil.copy(k / "Письмо Бета 93.pdf", M / "Скан_0007.pdf")
    # 15. Длинные кириллические пути
    deep = M / ("Документы, полученные от Ответчика в ходе досудебного урегулирования спора (переписка 2024–2025 гг.)" ) / \
        ("Входящая корреспонденция АО «Бета Энерго» № 1 (ноябрь) — копии, заверенные печатью организации") / \
        ("Дополнительные материалы к письмам и уведомлениям по Договору займа № 45-12-24")
    if os.name == "nt":
        from prilozh.paths import lp
        deep = Path(lp(deep))
    text_pdf(deep / "Уведомление о смене реквизитов от 05.11.2025 г. (входящий № 15-18-25-300) — копия.pdf",
             [letter(BETA_HEAD, "15-18-25/300", "05.11.2025", "ТОО «Альфа Строй»", "Уведомляем о смене банковских реквизитов.", "УВЕДОМЛЕНИЕ")])
    # 16. Архив с документами
    zbuf = M / "Архив документов.zip"
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("Справка банка.txt", "СПРАВКА\nБанк подтверждает поступление 100 000 000 тенге 20.03.2024 г.\nИсх. № 55 от 21.03.2024")
        z.writestr("../опасный.txt", "должен быть пропущен")
    # 17. Электронное письмо уже есть; видео
    (M / "Видео осмотра.mp4").write_bytes(b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isomiso2" + b"\x00" * 2000)
    # 18. Файл, не упомянутый в иске (для лотка «Непривязанные»)
    text_pdf(k / "Письмо 750 о направлении документов.pdf", [letter(ALFA_HEAD, "750", "05.10.2025", "АО «Бета Энерго»", "Направляем копии платежных документов.")])
    # 19. Почтовое уведомление о вручении претензии 701
    text_pdf(k / "Претензии" / "Почтовое уведомление 701.pdf", ["УВЕДОМЛЕНИЕ О ВРУЧЕНИИ\nАО «КАЗПОЧТА»\n\nРПО к претензии исх. № 701 от 01.09.2025\nВручено 05.09.2025 получателю АО «Бета Энерго»"])


def main(out: str) -> None:
    base = Path(out)
    base.mkdir(parents=True, exist_ok=True)
    make_claim(base / "Иск.docx")
    make_materials(base)
    n = sum(1 for _ in (base / "Материалы").rglob("*") if _.is_file())
    print(f"Создано: {base / 'Иск.docx'} и {n} файлов в {base / 'Материалы'}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "testset")
