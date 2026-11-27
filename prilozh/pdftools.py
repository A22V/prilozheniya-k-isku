"""Преобразования файлов для пакета (раздел 8.3): изображения → PDF A4, склейка, закладки, сжатие с проверкой
читаемости, разрезка по страницам и по размеру, штамп «Приложение № N», нумерация листов, невидимый текстовый слой,
очистка метаданных, письма → PDF."""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageOps

from . import ocr
from .paths import lp, new_temp, resource

A4 = fitz.paper_rect("a4")


def font_path(bold: bool = False, sans: bool = False) -> str:
    name = ("LiberationSans" if sans else "LiberationSerif") + ("-Bold" if bold else "-Regular") + ".ttf"
    return str(resource("assets", "fonts", name))


# --------------------------------------------------------------------------- изображения

def crop_to_sheet(img: Image.Image) -> Image.Image:
    """Кадрирование по краям листа и выравнивание перспективы (фото листа на столе)."""
    try:
        import cv2
        import numpy as np
    except Exception:  # noqa: BLE001
        return img
    arr = np.array(img.convert("RGB"))
    h, w = arr.shape[:2]
    scale = 1000 / max(h, w)
    small = cv2.resize(arr, (int(w * scale), int(h * scale)))
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(gray, 40, 140)
    edges = cv2.dilate(edges, None, iterations=2)
    cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return img
    c = max(cnts, key=cv2.contourArea)
    if cv2.contourArea(c) < 0.25 * small.shape[0] * small.shape[1]:
        return img
    peri = cv2.arcLength(c, True)
    approx = cv2.approxPolyDP(c, 0.02 * peri, True)
    if len(approx) != 4:
        x, y, ww, hh = cv2.boundingRect(c)
        return img.crop((int(x / scale), int(y / scale), int((x + ww) / scale), int((y + hh) / scale)))
    pts = approx.reshape(4, 2).astype("float32") / scale
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    tl, br = pts[np.argmin(s)], pts[np.argmax(s)]
    tr, bl = pts[np.argmin(d)], pts[np.argmax(d)]
    wid = int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
    hei = int(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
    if wid < 200 or hei < 200:
        return img
    M = cv2.getPerspectiveTransform(np.array([tl, tr, br, bl], dtype="float32"),
                                    np.array([[0, 0], [wid - 1, 0], [wid - 1, hei - 1], [0, hei - 1]], dtype="float32"))
    out = cv2.warpPerspective(arr, M, (wid, hei))
    return Image.fromarray(out)


def prepare_image(path: str, autocontrast: bool = False, crop: bool = False, frame: int = 0) -> Image.Image:
    im = Image.open(lp(path))
    if getattr(im, "n_frames", 1) > 1:
        im.seek(frame)
    im = ImageOps.exif_transpose(im)
    im.load()
    if im.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", im.size, (255, 255, 255))
        im2 = im.convert("RGBA")
        bg.paste(im2, mask=im2.split()[-1])
        im = bg
    elif im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    if crop:
        im = crop_to_sheet(im)
    if autocontrast:
        im = ImageOps.autocontrast(im, cutoff=0.5)
    return im


def images_to_pdf(paths: list[str], out: Path, autocontrast: bool = False, crop: bool = False, jpeg_quality: int = 85) -> Path:
    """Изображения → PDF формата A4 (вписывание с сохранением пропорций, поворот по EXIF)."""
    doc = fitz.open()
    for p in paths:
        n = 1
        try:
            with Image.open(lp(p)) as probe:
                n = getattr(probe, "n_frames", 1)
        except Exception:  # noqa: BLE001
            pass
        for fr in range(n):
            im = prepare_image(p, autocontrast, crop, fr)
            landscape = im.width > im.height
            rect = fitz.Rect(0, 0, A4.height, A4.width) if landscape else A4
            page = doc.new_page(width=rect.width, height=rect.height)
            buf = io.BytesIO()
            if im.mode == "L" and _is_bilevel(im):
                im.save(buf, "PNG", optimize=True)
            else:
                im.convert("RGB").save(buf, "JPEG", quality=jpeg_quality, optimize=True)
            margin = 14
            box = fitz.Rect(margin, margin, rect.width - margin, rect.height - margin)
            ratio = min(box.width / im.width, box.height / im.height)
            w, h = im.width * ratio, im.height * ratio
            target = fitz.Rect(box.x0 + (box.width - w) / 2, box.y0 + (box.height - h) / 2,
                               box.x0 + (box.width + w) / 2, box.y0 + (box.height + h) / 2)
            page.insert_image(target, stream=buf.getvalue())
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(lp(out), garbage=3, deflate=True)
    doc.close()
    return out


def _is_bilevel(im: Image.Image) -> bool:
    hist = im.histogram()
    return sum(hist[1:254]) < 0.02 * sum(hist)


# --------------------------------------------------------------------------- PDF

def extract_pages(src: str, pages: list[int], out: Path) -> Path:
    s = fitz.open(lp(src))
    d = fitz.open()
    for p in pages:
        d.insert_pdf(s, from_page=p, to_page=p)
    d.save(lp(out), garbage=3, deflate=True)
    d.close()
    s.close()
    return out


def merge_pdfs(parts: list[tuple[str, str]], out: Path, toc: bool = True, toc_page_title: str | None = None) -> Path:
    """Склейка с закладками: parts = [(путь, заголовок закладки)]. toc_page_title — добавить страницу оглавления."""
    d = fitz.open()
    bookmarks = []
    for path, title in parts:
        s = fitz.open(lp(path))
        start = d.page_count
        d.insert_pdf(s)
        bookmarks.append((title, start))
        s.close()
    if toc_page_title and bookmarks:
        page = d.new_page(0, width=A4.width, height=A4.height)
        page.insert_font(fontname="lib", fontfile=font_path())
        page.insert_font(fontname="libb", fontfile=font_path(True))
        page.insert_text((60, 70), toc_page_title, fontname="libb", fontsize=14)
        y = 105
        for title, start in bookmarks:
            line = f"{title}"
            num = f"{start + 2}"
            if y > A4.height - 60:
                break
            page.insert_textbox(fitz.Rect(60, y - 11, A4.width - 100, y + 30), line, fontname="lib", fontsize=10.5)
            page.insert_text((A4.width - 80, y), num, fontname="lib", fontsize=10.5)
            y += 16 * max(1, len(line) // 80 + 1)
        bookmarks = [(t, s + 1) for t, s in bookmarks]
    if toc:
        d.set_toc([[1, t[:200], s + 1] for t, s in bookmarks])
    d.save(lp(out), garbage=3, deflate=True)
    d.close()
    return out


def page_count(path: str) -> int:
    try:
        with fitz.open(lp(path)) as d:
            return d.page_count
    except Exception:  # noqa: BLE001
        return 0


def stamp_and_number(path: Path, stamp_text: str | None, start_number: int | None) -> int:
    """Штамп «Приложение № N к иску» в правом верхнем углу первого листа и сквозная нумерация листов.
    Возвращает число страниц."""
    d = fitz.open(lp(path))
    n = d.page_count
    for i, page in enumerate(d):
        page.insert_font(fontname="lib", fontfile=font_path())
        r = page.rect
        if stamp_text and i == 0:
            box = fitz.Rect(r.width - 210, 14, r.width - 18, 44)
            page.draw_rect(box, color=(0.15, 0.25, 0.6), width=0.8, overlay=True)
            page.insert_textbox(box + (4, 3, -4, -2), stamp_text, fontname="lib", fontsize=9, color=(0.15, 0.25, 0.6), align=1, overlay=True)
        if start_number is not None:
            page.insert_text((r.width - 46, r.height - 16), str(start_number + i), fontname="lib", fontsize=9, overlay=True)
    tmp = path.with_suffix(".tmp.pdf")
    d.save(lp(tmp), garbage=3, deflate=True)
    d.close()
    os.replace(lp(tmp), lp(path))
    return n


def add_text_layer(path: Path, pages_words: dict[int, tuple[list, list[int]]]) -> None:
    """Невидимый текстовый слой по результатам OCR: {страница: (слова [[text,x,y,w,h]], [ширина, высота изображения])}."""
    d = fitz.open(lp(path))
    for pno, (words, size) in pages_words.items():
        if pno >= d.page_count or not words or not size:
            continue
        page = d[pno]
        page.insert_font(fontname="lib", fontfile=font_path())
        sx = page.rect.width / max(1, size[0])
        sy = page.rect.height / max(1, size[1])
        for t, x, y, w, h in words:
            fs = max(4.0, h * sy * 0.9)
            try:
                page.insert_text((x * sx, (y + h) * sy), t, fontname="lib", fontsize=fs, render_mode=3)
            except Exception:  # noqa: BLE001
                pass
    tmp = path.with_suffix(".tmp.pdf")
    d.save(lp(tmp), garbage=3, deflate=True)
    d.close()
    os.replace(lp(tmp), lp(path))


def clean_metadata(path: Path) -> None:
    d = fitz.open(lp(path))
    d.set_metadata({})
    try:
        d.del_xml_metadata()
    except Exception:  # noqa: BLE001
        pass
    tmp = path.with_suffix(".tmp.pdf")
    d.save(lp(tmp), garbage=3, deflate=True)
    d.close()
    os.replace(lp(tmp), lp(path))


def clean_docx_metadata(path: Path) -> None:
    import zipfile
    tmp = path.with_suffix(".tmp.docx")
    with zipfile.ZipFile(lp(path)) as zin, zipfile.ZipFile(lp(tmp), "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "docProps/core.xml":
                s = data.decode("utf-8")
                s = re.sub(r"<dc:creator>.*?</dc:creator>", "<dc:creator></dc:creator>", s, flags=re.S)
                s = re.sub(r"<cp:lastModifiedBy>.*?</cp:lastModifiedBy>", "<cp:lastModifiedBy></cp:lastModifiedBy>", s, flags=re.S)
                data = s.encode("utf-8")
            zout.writestr(item, data)
    os.replace(lp(tmp), lp(path))


# --------------------------------------------------------------------------- сжатие с проверкой читаемости

LEVELS = ["none", "lossless", "standard", "strong"]


def _compress(src: Path, out: Path, level: str) -> None:
    d = fitz.open(lp(src))
    if level in ("standard", "strong"):
        try:
            if level == "standard":
                d.rewrite_images(dpi_threshold=170, dpi_target=150, quality=75, lossy=True, lossless=True, bitonal=False, color=True, gray=True)
            else:
                d.rewrite_images(dpi_threshold=210, dpi_target=200, quality=60, lossy=True, lossless=True, bitonal=True, color=True, gray=True, set_to_gray=True)
        except Exception:  # noqa: BLE001
            pass
    d.save(lp(out), garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, clean=True, use_objstms=1)
    d.close()


def _ocr_score(path: Path, page: int) -> float:
    try:
        with fitz.open(lp(path)) as d:
            if page >= d.page_count:
                return 0.0
            pg = d[page]
            if pg.get_text().strip():
                return 1.0
            pix = pg.get_pixmap(dpi=200)
            img = Image.frombytes("RGB" if pix.n >= 3 else "L", (pix.width, pix.height), pix.samples)
        r = ocr.ocr_image(img, try_hard=False, timeout=60)
        return r.quality * max(1, len(r.words))
    except Exception:  # noqa: BLE001
        return 0.0


def compress_pdf(src: Path, out: Path, level: str, check_readability: bool = True) -> dict:
    """Сжать PDF; при падении качества распознавания > 10% — откат на уровень ниже; больше исходного — берётся исходный."""
    info = {"level": level, "applied": "none", "before": os.path.getsize(lp(src)), "after": 0, "notes": []}
    if level == "none":
        shutil.copy2(lp(src), lp(out))
        info["after"] = info["before"]
        return info
    idx = LEVELS.index(level)
    control_page = 0
    base_score = None
    tmpdir = new_temp("cmp")
    try:
        while idx >= 1:
            lvl = LEVELS[idx]
            cand = tmpdir / f"c_{lvl}.pdf"
            try:
                _compress(src, cand, lvl)
            except Exception as e:  # noqa: BLE001
                info["notes"].append(f"сжатие «{lvl}» не удалось: {type(e).__name__}")
                idx -= 1
                continue
            if check_readability and lvl in ("standard", "strong") and ocr.available():
                if base_score is None:
                    base_score = _ocr_score(src, control_page)
                after = _ocr_score(cand, control_page)
                if base_score > 0 and after < base_score * 0.9:
                    info["notes"].append(f"уровень «{lvl}» ухудшил читаемость — откат на уровень ниже")
                    idx -= 1
                    continue
            size = os.path.getsize(lp(cand))
            if size >= info["before"]:
                info["notes"].append("сжатый файл не меньше исходного — оставлен исходный")
                shutil.copy2(lp(src), lp(out))
                info["after"] = info["before"]
                return info
            shutil.move(str(cand), lp(out))
            info["applied"] = lvl
            info["after"] = size
            return info
        shutil.copy2(lp(src), lp(out))
        info["after"] = info["before"]
        return info
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def external_compress(src: Path, out: Path, exe: str, args: list[str]) -> bool:
    """Внешний сжиматель (например, собственная программа «Сжатие PDF»)."""
    if not exe or not os.path.exists(exe):
        return False
    a = [x.replace("{in}", str(src)).replace("{out}", str(out)) for x in args]
    try:
        subprocess.run([exe, *a], capture_output=True, timeout=900, creationflags=0x08000000 if os.name == "nt" else 0)
        return out.exists() and out.stat().st_size > 0
    except Exception:  # noqa: BLE001
        return False


def split_pdf_by_size(src: Path, max_bytes: int, out_dir: Path, stem: str) -> list[Path]:
    """Разделить PDF на части не больше max_bytes: «…_часть_1_из_3.pdf»."""
    d = fitz.open(lp(src))
    n = d.page_count
    total = os.path.getsize(lp(src))
    est_parts = max(2, int(total / (max_bytes * 0.85)) + 1)
    chunks = []
    per = max(1, n // est_parts)
    start = 0
    while start < n:
        end = min(n, start + per)
        # подобрать: уменьшать, пока часть не влезет
        while True:
            part = fitz.open()
            part.insert_pdf(d, from_page=start, to_page=end - 1)
            data = part.tobytes(garbage=3, deflate=True)
            part.close()
            if len(data) <= max_bytes or end - start == 1:
                break
            end = start + max(1, (end - start) // 2)
        chunks.append((start, end, data))
        start = end
    d.close()
    out = []
    k = len(chunks)
    for i, (_s, _e, data) in enumerate(chunks, 1):
        p = out_dir / f"{stem}_часть_{i}_из_{k}.pdf"
        Path(lp(p)).write_bytes(data)
        out.append(p)
    return out


# --------------------------------------------------------------------------- письма и текст → PDF

def text_to_pdf(title: str, header_lines: list[str], body: str, out: Path) -> Path:
    """Письмо EML/MSG или текст → PDF с шапкой (от, кому, дата, тема)."""
    import html
    css = f"""@font-face {{ font-family: Body; src: url({Path(font_path()).name}); }}
@font-face {{ font-family: Body; font-weight: bold; src: url({Path(font_path(True)).name}); }}
* {{ font-family: Body; }} body {{ font-size: 11pt; }} h1 {{ font-size: 13pt; }}
.h {{ color: #333; font-size: 10pt; }} pre {{ font-family: Body; white-space: pre-wrap; }}"""
    head = "".join(f"<div class='h'>{html.escape(x)}</div>" for x in header_lines)
    content = f"<h1>{html.escape(title)}</h1>{head}<hr/><pre>{html.escape(body)}</pre>"
    story = fitz.Story(content, user_css=css, archive=fitz.Archive(str(Path(font_path()).parent)))
    writer = fitz.DocumentWriter(lp(out))
    mediabox = A4
    where = mediabox + (56, 56, -56, -56)
    more = True
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    return out


def html_to_pdf(html_text: str, out: Path, landscape: bool = False) -> Path:
    css = f"""@font-face {{ font-family: Body; src: url({Path(font_path()).name}); }}
@font-face {{ font-family: Body; font-weight: bold; src: url({Path(font_path(True)).name}); }}
* {{ font-family: Body; }} body {{ font-size: 10.5pt; }} h1 {{ font-size: 14pt; }} h2 {{ font-size: 12pt; margin-top: 10pt; }}
table {{ border-collapse: collapse; width: 100%; }} td, th {{ border: 0.5pt solid #777; padding: 2pt 4pt; vertical-align: top; font-size: 9.5pt; }}
th {{ background-color: #e8ecf4; }} .red {{ color: #b00020; }} .yellow {{ color: #8a6d00; }} .info {{ color: #335; }} .small {{ font-size: 8pt; color: #555; }}"""
    story = fitz.Story(html_text, user_css=css, archive=fitz.Archive(str(Path(font_path()).parent)))
    writer = fitz.DocumentWriter(lp(out))
    mediabox = fitz.Rect(0, 0, A4.height, A4.width) if landscape else A4
    where = mediabox + (40, 40, -40, -40)
    more = True
    page_no = 0
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
        page_no += 1
    writer.close()
    return out
