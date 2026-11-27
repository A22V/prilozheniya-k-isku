"""Определение типа файла по содержимому и извлечение текста из всех поддерживаемых форматов (раздел 3)."""
from __future__ import annotations

import email
import email.policy
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from PIL import Image, ImageOps

from . import ocr
from .paths import IS_WIN, lp, new_temp

IMAGE_KINDS = {"jpg", "png", "bmp", "gif", "webp", "tiff", "heic"}
MEDIA_KINDS = {"video", "audio"}
SIG_EXT = {".cms", ".sig", ".p7s", ".p7m", ".sgn"}
OFFICE_KINDS = {"docx", "doc", "rtf", "odt", "xlsx", "xls", "ods"}

try:
    import pillow_heif  # noqa: F401
    pillow_heif.register_heif_opener()
    HEIF_OK = True
except Exception:  # noqa: BLE001
    HEIF_OK = False

Image.MAX_IMAGE_PIXELS = 300_000_000


def detect_kind(path: Path) -> str:
    """Тип файла по содержимому (а не по расширению)."""
    ext = path.suffix.lower()
    if ext in SIG_EXT:
        return "sig"
    try:
        with open(lp(path), "rb") as f:
            head = f.read(4096)
    except OSError:
        return "unreadable"
    if not head:
        return "empty"
    if head.startswith(b"%PDF") or b"%PDF-" in head[:1024]:
        return "pdf"
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        try:
            with zipfile.ZipFile(lp(path)) as z:
                names = set(z.namelist())
                if "word/document.xml" in names:
                    return "docx"
                if "xl/workbook.xml" in names:
                    return "xlsx"
                if "mimetype" in names:
                    mt = z.read("mimetype").decode("ascii", "ignore")
                    if "opendocument.text" in mt:
                        return "odt"
                    if "opendocument.spreadsheet" in mt:
                        return "ods"
                if "ppt/presentation.xml" in names:
                    return "pptx"
        except zipfile.BadZipFile:
            return "corrupt"
        return "zip"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        try:
            import olefile
            with olefile.OleFileIO(lp(path)) as ole:
                streams = ["/".join(s) for s in ole.listdir()]
                if any(s.startswith("__substg1.0_") for s in streams):
                    return "msg"
                if "WordDocument" in streams:
                    return "doc"
                if "Workbook" in streams or "Book" in streams:
                    return "xls"
        except Exception:  # noqa: BLE001
            pass
        return {".doc": "doc", ".xls": "xls", ".msg": "msg"}.get(ext, "ole")
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG"):
        return "png"
    if head.startswith(b"GIF8"):
        return "gif"
    if head.startswith(b"BM") and ext == ".bmp":
        return "bmp"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "video"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"heis", b"hevc", b"hevx", b"avif"):
            return "heic"
        if brand in (b"M4A ", b"M4B "):
            return "audio"
        return "video"
    if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio"
    if head.startswith(b"{\\rtf"):
        return "rtf"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if head.startswith(b"Rar!"):
        return "rar"
    if head.startswith(b"\x1aE\xdf\xa3"):
        return "video"
    if ext == ".lnk" or head.startswith(b"L\x00\x00\x00\x01\x14\x02\x00"):
        return "lnk"
    # текстовые форматы
    sample = head
    if b"\x00" in sample and not (sample.startswith(b"\xff\xfe") or sample.startswith(b"\xfe\xff")):
        return "binary"
    txt = decode_text(sample)
    if ext == ".eml" or re.search(r"^(?:From|Received|Return-Path|Subject|MIME-Version|Message-ID):", txt, re.M | re.I) and ext in (".eml", ".txt", ""):
        if re.search(r"^(?:From|Subject|Date):", txt, re.M | re.I):
            return "eml"
    if ext == ".csv":
        return "csv"
    if ext in (".htm", ".html") or re.search(r"<html|<!doctype html", txt[:500], re.I):
        return "html"
    if ext == ".xml":
        return "xml"
    return "txt"


def decode_text(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    # обрезанный многобайтный символ в конце выборки
    try:
        return data[:-3].decode("utf-8") if len(data) > 3 else data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    cp = data.decode("cp1251", "replace")
    cyr = len(re.findall(r"[А-Яа-я]", cp))
    if cyr >= len(data) * 0.1 or cyr > 20:
        return cp
    try:
        alt = data.decode("cp866")
        if len(re.findall(r"[А-Яа-я]", alt)) > cyr:
            return alt
    except UnicodeDecodeError:
        pass
    return cp


# --------------------------------------------------------------------------- результаты

def _page(text: str, source: str, quality: float = 1.0, header: str = "", **kw) -> dict:
    d = {"text": text, "source": source, "quality": round(quality, 3), "header": header}
    d.update(kw)
    return d


def _w(code: str, level: str, text: str) -> dict:
    return {"code": code, "level": level, "text": text}


def pages_to_process(n: int, mode: str) -> list[int]:
    if mode == "full" or n <= 4:
        return list(range(n))
    return sorted({0, 1, n - 1})


def extract_file(path: Path, mode: str = "fast", passwords: list[str] | None = None, progress=None,
                 timeout: int = 120, temp_root: Path | None = None) -> dict:
    """Извлечь текст и признаки из файла. Возвращает словарь, пригодный для JSON-кэша."""
    path = Path(path)
    kind = detect_kind(path)
    res: dict = {"kind": kind, "pages": [], "page_count": 0, "meta": {}, "warnings": [], "derived": []}
    try:
        size = os.path.getsize(lp(path))
    except OSError:
        size = -1
    res["meta"]["size"] = size
    if kind == "empty" or size == 0:
        res["kind"] = "empty"
        res["warnings"].append(_w("empty", "red", "Пустой файл (0 байт)"))
        return res
    try:
        if kind == "pdf":
            _pdf(path, res, mode, passwords or [], progress, timeout)
        elif kind in IMAGE_KINDS:
            _image(path, res, kind, mode, timeout)
        elif kind == "docx":
            _docx(path, res)
        elif kind in ("doc", "rtf", "odt"):
            _office_other(path, res, kind)
        elif kind in ("xlsx", "xls", "ods", "csv"):
            _sheet(path, res, kind)
        elif kind in ("txt", "html", "xml"):
            data = Path(lp(path)).read_bytes()
            t = decode_text(data)
            if kind == "html":
                t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", t, flags=re.S | re.I)
                t = re.sub(r"<[^>]+>", " ", t)
            res["pages"] = [_page(t, "text", 1.0, header=_head(t))]
            res["page_count"] = 1
        elif kind == "eml":
            _eml(path, res, temp_root)
        elif kind == "msg":
            _msg(path, res, temp_root)
        elif kind in ("zip", "7z", "rar"):
            _archive(path, res, kind, passwords or [], temp_root)
        elif kind in MEDIA_KINDS:
            _media(path, res)
        elif kind == "sig":
            res["meta"]["signature_file"] = True
        elif kind == "lnk":
            res["warnings"].append(_w("lnk", "info", "Ярлык — не открывается"))
        elif kind == "corrupt":
            res["warnings"].append(_w("corrupt", "red", "Файл повреждён (архив Office/ZIP не читается)"))
        elif kind == "unreadable":
            res["warnings"].append(_w("unreadable", "red", "Файл не удалось открыть"))
        else:
            res["warnings"].append(_w("unknown", "yellow", "Формат не распознан"))
    except PermissionError:
        res["warnings"].append(_w("locked", "red", "Файл открыт другой программой или нет прав на чтение. Закройте его и нажмите «Повторить»"))
        res["error"] = "locked"
    except (FileNotFoundError, NotADirectoryError) as e:
        res["warnings"].append(_w("io", "red", f"Не удалось распаковать или прочитать: слишком длинный путь или недоступная папка ({type(e).__name__})"))
        res["error"] = str(e)[:300]
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, EOFError) as e:
        res["warnings"].append(_w("corrupt", "red", f"Файл повреждён или не читается ({type(e).__name__})"))
        res["error"] = str(e)[:300]
    except Exception as e:  # noqa: BLE001
        res["warnings"].append(_w("corrupt", "red", f"Ошибка чтения файла ({type(e).__name__})"))
        res["error"] = str(e)[:300]
    if res["pages"] and not any(pg.get("text", "").strip() for pg in res["pages"]) and kind not in MEDIA_KINDS | {"zip", "7z", "rar", "sig"}:
        if not any(w["code"] in ("blank", "encrypted") for w in res["warnings"]):
            res["warnings"].append(_w("no_text", "yellow", "Текст не найден (пустые страницы или не распознано)"))
    return res


def _head(text: str, lines: int = 18) -> str:
    out = [ln for ln in text.splitlines() if ln.strip()][:lines]
    return "\n".join(out)


# --------------------------------------------------------------------------- PDF

def _pdf(path: Path, res: dict, mode: str, passwords: list[str], progress, timeout: int) -> None:
    import pymupdf as fitz
    doc = fitz.open(lp(path))
    meta = res["meta"]
    if doc.needs_pass:
        ok = False
        for pw in passwords:
            if pw and doc.authenticate(pw):
                ok = True
                meta["password_used"] = True
                break
        if not ok:
            res["warnings"].append(_w("encrypted", "red", "PDF защищён паролем на открытие — не прочитан. Укажите пароль; суд может не открыть такой файл"))
            meta["encrypted"] = True
            res["page_count"] = 0
            return
        res["warnings"].append(_w("encrypted_open", "yellow", "PDF защищён паролем: суд может не открыть такой файл"))
        meta["encrypted"] = True
    perms = doc.permissions
    if doc.is_encrypted or (perms is not None and perms != -1 and not (perms & fitz.PDF_PERM_PRINT and perms & fitz.PDF_PERM_COPY)):
        if not meta.get("encrypted") and perms != -1:
            if not (perms & fitz.PDF_PERM_PRINT) or not (perms & fitz.PDF_PERM_COPY):
                res["warnings"].append(_w("restricted", "yellow", "PDF с запретом печати или копирования"))
                meta["restricted"] = True
    try:
        sig = doc.get_sigflags()
    except Exception:  # noqa: BLE001
        sig = -1
    signed = sig is not None and sig > 0
    if not signed:
        signed = _pdf_has_signature_bytes(path)
    if signed:
        meta["signed"] = True
        res["warnings"].append(_w("signed", "info", "PDF подписан ЭЦП — будет приложен только как есть"))
    m = doc.metadata or {}
    for k in ("author", "creator", "producer", "title", "creationDate", "modDate"):
        if m.get(k):
            meta["pdf_" + k] = m[k]
    n = doc.page_count
    res["page_count"] = n
    todo = set(pages_to_process(n, mode))
    pages = []
    for i in range(n):
        page = doc[i]
        try:
            text = page.get_text("text") or ""
        except Exception:  # noqa: BLE001
            text = ""
        has_images = bool(page.get_images(full=False))
        q = ocr.text_quality(text) if text.strip() else 0.0
        stripped = text.strip()
        need_ocr = (len(stripped) < 25 and has_images) or (stripped and q < 0.35 and len(stripped) > 40)
        header = _pdf_header(page) if stripped and not need_ocr else ""
        entry = _page(text, "text" if stripped else "none", q if stripped else 0.0, header)
        if need_ocr:
            entry["source"] = "pending_ocr"
            if stripped and q < 0.35:
                entry["garbled"] = True
            if i in todo:
                if progress:
                    progress(f"Распознавание: стр. {i + 1} из {n}")
                _ocr_pdf_page(page, entry, timeout)
        if i in todo or entry["source"] == "text":
            st = _page_stats(page)
            if len((entry.get("text") or "").strip()) > 15:
                st["blank"] = False
            entry.update(st)
        pages.append(entry)
    res["pages"] = pages
    if any(p.get("garbled") for p in pages):
        res["warnings"].append(_w("garbled", "info", "Текстовый слой PDF повреждён (битая кодировка) — использовано распознавание"))
    scanned = sum(1 for p in pages if p["source"] in ("ocr", "pending_ocr"))
    meta["scan_pages"] = scanned
    meta["text_pages"] = sum(1 for p in pages if p["source"] == "text")
    meta["kind_detail"] = "scan" if scanned == n else ("mixed" if scanned else "text")
    blanks = [i + 1 for i, p in enumerate(pages) if p.get("blank")]
    if blanks:
        res["warnings"].append(_w("blank", "yellow", f"Пустые, чёрные или сильно размытые листы: {', '.join(map(str, blanks[:20]))}"))
    if n == 0:
        res["warnings"].append(_w("empty_pdf", "red", "PDF без страниц"))
    doc.close()


def _pdf_has_signature_bytes(path: Path) -> bool:
    try:
        size = os.path.getsize(lp(path))
        with open(lp(path), "rb") as f:
            if size <= 8 * 1024 * 1024:
                data = f.read()
            else:
                data = f.read(4 * 1024 * 1024)
                f.seek(-4 * 1024 * 1024, 2)
                data += f.read()
        return b"/ByteRange" in data and (b"/Sig" in data or b"adbe.pkcs7" in data or b"ETSI.CAdES" in data)
    except OSError:
        return False


def _pdf_header(page) -> str:
    try:
        h = page.rect.height
        blocks = page.get_text("blocks")
        top = [b for b in blocks if b[1] < h * 0.33 and b[6] == 0]
        top.sort(key=lambda b: (round(b[1] / 5), b[0]))
        return "\n".join(b[4].strip() for b in top)[:2000]
    except Exception:  # noqa: BLE001
        return ""


def _page_stats(page) -> dict:
    """Пустой / чёрный / размытый лист — по уменьшенной картинке страницы."""
    try:
        import numpy as np
        pix = page.get_pixmap(dpi=24, colorspace="gray" if False else None)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, 0].astype("float32")
        mean, std = float(arr.mean()), float(arr.std())
        blank = std < 4.0 or mean < 25
        return {"blank": bool(blank), "ink": round(255 - mean, 1)}
    except Exception:  # noqa: BLE001
        return {}


def _ocr_pdf_page(page, entry: dict, timeout: int) -> None:
    pix = page.get_pixmap(dpi=300)
    img = Image.frombytes("RGB" if pix.n >= 3 else "L", (pix.width, pix.height), pix.samples if pix.n in (1, 3) else pix.samples)
    r = ocr.ocr_image(img, src_dpi=300, timeout=timeout)
    _fill_from_ocr(entry, r, page.rect.width / pix.width * 1.0)


def _fill_from_ocr(entry: dict, r: "ocr.OcrResult", pt_per_px: float) -> None:
    if r.error:
        entry["source"] = "ocr_error"
        entry["error"] = r.error
        return
    entry["text"] = r.text
    entry["source"] = "ocr"
    entry["quality"] = round(r.quality, 3)
    entry["ocr_conf"] = round(r.conf, 1)
    entry["rotation"] = r.rotation
    # шапка: строки из верхней трети
    lines: dict = {}
    for w in r.words:
        if w.box[1] < r.height * 0.33:
            lines.setdefault(w.line_key, []).append(w.text)
    entry["header"] = "\n".join(" ".join(v) for v in lines.values())
    # подписи на листе: есть ли «чернила» без текста в нижней четверти — определяется позже по изображению
    entry["words"] = [[w.text, round(w.box[0] / r.scale), round(w.box[1] / r.scale), round(w.box[2] / r.scale),
                       round(w.box[3] / r.scale)] for w in r.words][:4000] if r.rotation == 0 else []
    entry["img_size"] = [round(r.width / r.scale), round(r.height / r.scale)]
    if r.poor:
        entry["poor"] = True


# --------------------------------------------------------------------------- изображения

def _image(path: Path, res: dict, kind: str, mode: str, timeout: int) -> None:
    if kind == "heic" and not HEIF_OK:
        res["warnings"].append(_w("heic", "yellow", "Фото HEIC: модуль конвертации недоступен"))
        return
    im = Image.open(lp(path))
    meta = res["meta"]
    try:
        exif = im.getexif()
        dto = exif.get_ifd(0x8769).get(36867) or exif.get(306)
        if dto:
            m = re.match(r"(\d{4}):(\d{2}):(\d{2})", str(dto))
            if m:
                meta["exif_date"] = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
                tm = re.search(r"(\d{2}):(\d{2}):(\d{2})$", str(dto))
                meta["exif_datetime"] = f"{meta['exif_date']} {tm.group(0)}" if tm else meta["exif_date"]
        orient = exif.get(274)
        if orient and orient != 1:
            meta["exif_orientation"] = int(orient)
    except Exception:  # noqa: BLE001
        pass
    frames = getattr(im, "n_frames", 1) if kind in ("tiff", "gif") else 1
    res["page_count"] = frames
    meta["width"], meta["height"] = im.size
    todo = set(pages_to_process(frames, mode))
    pages = []
    for i in range(frames):
        if frames > 1:
            im.seek(i)
        entry = _page("", "pending_ocr", 0.0)
        if i in todo:
            frame = im.copy()
            if frames == 1:
                frame = ImageOps.exif_transpose(frame)
            frame.load()
            r = ocr.ocr_image(frame, src_dpi=ocr.image_dpi(im), timeout=timeout)
            sx = 1.0
            _fill_from_ocr(entry, r, sx)
            # двуязычный документ в две колонки
            if r.words and _two_columns(r):
                cols = ocr.ocr_columns(frame, ocr.image_dpi(im), timeout)
                if cols:
                    left, right = cols
                    entry["columns"] = [left.text, right.text]
                    ru = right if _ru_score(right.text) >= _ru_score(left.text) else left
                    entry["text"] = left.text + "\n\n" + right.text
                    entry["header"] = _head(ru.text, 12)
                    entry["bilingual"] = True
            try:
                import numpy as np
                small = frame.convert("L").resize((max(1, frame.width // 20), max(1, frame.height // 20)))
                arr = np.asarray(small, dtype="float32")
                entry["blank"] = bool((arr.std() < 4.0 or arr.mean() < 25) and len(entry.get("text", "").strip()) < 15)
            except Exception:  # noqa: BLE001
                pass
        pages.append(entry)
    res["pages"] = pages
    if any(p.get("poor") for p in pages):
        res["warnings"].append(_w("poor_ocr", "yellow", "Плохо читается (низкое качество распознавания)"))


def _two_columns(r) -> bool:
    if len(r.words) < 40:
        return False
    w = r.width
    centers = [wd.box[0] + wd.box[2] / 2 for wd in r.words if wd.box[2] < w * 0.4]
    if not centers:
        return False
    left = sum(1 for c in centers if c < w * 0.45)
    right = sum(1 for c in centers if c > w * 0.55)
    mid = sum(1 for c in centers if w * 0.47 < c < w * 0.53)
    kz = len(re.findall(r"[әғқңөұүһі]", r.text.lower()))
    return left > 15 and right > 15 and mid < 0.03 * len(centers) and kz > 5


def _ru_score(t: str) -> float:
    letters = re.findall(r"[а-яёәғқңөұүһі]", t.lower())
    if not letters:
        return 0
    kz = sum(1 for c in letters if c in "әғқңөұүһі")
    return 1 - kz / len(letters) * 5


# --------------------------------------------------------------------------- Office

def _docx(path: Path, res: dict) -> None:
    from .docreader import docx_service_warnings, read_docx
    d = read_docx(path)
    text = "\n".join(p.full for p in d.paras if not p.footnote)
    hf = d.meta.get("headers_footers", "")
    res["pages"] = [_page(text, "text", 1.0, header=_head(text))]
    res["page_count"] = int(d.meta.get("pages") or 1)
    res["meta"].update({k: v for k, v in d.meta.items() if k != "headers_footers"})
    res["meta"]["headers_footers"] = hf[:500]
    struck = " ".join(p.struck for p in d.paras if p.struck)
    if struck:
        res["meta"]["struck_text"] = struck[:2000]
    res["warnings"].extend(docx_service_warnings(d.meta))
    if d.meta.get("macros"):
        res["warnings"].append(_w("macros", "info", "Документ с макросами — макросы не выполняются"))


def find_soffice() -> str | None:
    from .paths import app_root
    cands = [
        app_root() / "LibreOfficePortable" / "App" / "libreoffice" / "program" / "soffice.exe",
        app_root() / "libreoffice" / "program" / "soffice.exe",
    ]
    for c in cands:
        if c.exists():
            return str(c)
    for name in ("soffice", "libreoffice"):
        w = shutil.which(name)
        if w:
            return w
    if IS_WIN:
        for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
            c = Path(base) / "LibreOffice" / "program" / "soffice.exe"
            if base and c.exists():
                return str(c)
    return None


def office_convert(src: Path, target_ext: str, out_dir: Path) -> Path | None:
    """Конвертация через MS Office (COM) или LibreOffice. target_ext: 'pdf' | 'docx'.
    Word и LibreOffice не работают с длинными путями — конвертируется копия во временной папке с коротким путём."""
    out_dir = Path(out_dir)
    Path(lp(out_dir, 60)).mkdir(parents=True, exist_ok=True)
    short = Path(tempfile.mkdtemp(prefix="cv_", dir=_short_temp_root()))
    try:
        tmp_src = short / ("in" + Path(src).suffix.lower())
        shutil.copyfile(lp(src), tmp_src)
        res = _office_convert_short(tmp_src, target_ext, short / "out")
        if not res:
            return None
        final = Path(lp(out_dir / (Path(src).stem[:60] + "." + target_ext)))
        shutil.copyfile(res, final)
        return final
    except OSError:
        return None
    finally:
        shutil.rmtree(short, ignore_errors=True)


def _short_temp_root() -> str:
    """Временная папка с коротким путём без особенностей (для Word/LibreOffice)."""
    for base in (os.environ.get("TEMP"), os.environ.get("TMP"), os.environ.get("PROGRAMDATA"), tempfile.gettempdir()):
        if base and len(base) < 120:
            try:
                d = Path(base) / "PrilozhConv"
                d.mkdir(parents=True, exist_ok=True)
                return str(d)
            except OSError:
                continue
    return tempfile.gettempdir()


def _office_convert_short(src: Path, target_ext: str, out_dir: Path) -> Path | None:
    out_dir.mkdir(parents=True, exist_ok=True)
    src = Path(src)
    if IS_WIN:
        r = _ms_office_convert(src, target_ext, out_dir)
        if r:
            return r
    so = find_soffice()
    if so:
        try:
            profile = new_temp("lo_profile")
            subprocess.run([so, f"-env:UserInstallation=file:///{str(profile).replace(os.sep, '/')}", "--headless",
                            "--norestore", "--convert-to", target_ext, "--outdir", str(out_dir), str(src)],
                           capture_output=True, timeout=180, creationflags=0x08000000 if IS_WIN else 0)
            cand = out_dir / (src.stem + "." + target_ext)
            shutil.rmtree(profile, ignore_errors=True)
            if cand.exists():
                return cand
        except Exception:  # noqa: BLE001
            pass
    return None


def _ms_office_convert(src: Path, target_ext: str, out_dir: Path) -> Path | None:
    try:
        import pythoncom
        import win32com.client
    except Exception:  # noqa: BLE001
        return None
    out = out_dir / (src.stem + "." + target_ext)
    ext = src.suffix.lower()
    pythoncom.CoInitialize()
    try:
        if ext in (".xls", ".xlsx", ".xlsm", ".csv", ".ods"):
            if target_ext != "pdf":
                return None
            app = win32com.client.DispatchEx("Excel.Application")
            app.Visible = False
            app.DisplayAlerts = False
            app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable — макросы отключены
            try:
                wb = app.Workbooks.Open(str(src), ReadOnly=True, UpdateLinks=0)
                wb.ExportAsFixedFormat(0, str(out))
                wb.Close(False)
            finally:
                app.Quit()
        else:
            app = win32com.client.DispatchEx("Word.Application")
            app.Visible = False
            app.DisplayAlerts = 0
            app.AutomationSecurity = 3
            try:
                d = app.Documents.Open(str(src), ReadOnly=True, AddToRecentFiles=False, ConfirmConversions=False)
                if target_ext == "pdf":
                    d.ExportAsFixedFormat(str(out), 17)
                else:
                    d.SaveAs2(str(out), 16)
                d.Close(False)
            finally:
                app.Quit()
        return out if out.exists() else None
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger("prilozh").warning("Конвертация через MS Office не удалась (%s): %s", src.name, e)
        return None
    finally:
        pythoncom.CoUninitialize()


def convert_to_docx(src: Path) -> Path | None:
    return office_convert(src, "docx", new_temp("conv"))


def _office_other(path: Path, res: dict, kind: str) -> None:
    text = ""
    if kind == "rtf":
        from striprtf.striprtf import rtf_to_text
        raw = Path(lp(path)).read_bytes().decode("latin-1")
        try:
            text = rtf_to_text(raw, encoding="cp1251", errors="replace")
        except TypeError:
            text = rtf_to_text(raw)
    elif kind == "odt":
        with zipfile.ZipFile(lp(path)) as z:
            xml = z.read("content.xml").decode("utf-8", "replace")
        xml = re.sub(r"<text:tab/>", "\t", xml)
        xml = re.sub(r"<text:line-break/>", "\n", xml)
        xml = re.sub(r"</text:(?:p|h)>", "\n", xml)
        xml = re.sub(r"<text:s(?: text:c=\"(\d+)\")?/>", lambda m: " " * int(m.group(1) or 1), xml)
        # удалённые в режиме рецензирования фрагменты
        xml = re.sub(r"<text:tracked-changes>.*?</text:tracked-changes>", "", xml, flags=re.S)
        text = re.sub(r"<[^>]+>", "", xml)
        import html
        text = html.unescape(text)
    elif kind == "doc":
        conv = convert_to_docx(path)
        if conv:
            _docx(conv, res)
            res["kind"] = "doc"
            return
        res["warnings"].append(_w("doc_unread", "yellow", "Старый формат .doc: нужен MS Word или LibreOffice для чтения"))
        return
    res["pages"] = [_page(text, "text", 1.0, header=_head(text))]
    res["page_count"] = 1


def _sheet(path: Path, res: dict, kind: str) -> None:
    parts = []
    if kind == "xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(lp(path), read_only=True, data_only=True)
        for ws in wb.worksheets:
            parts.append(f"[{ws.title}]")
            for row in ws.iter_rows(values_only=True):
                vals = [str(v) for v in row if v is not None and str(v).strip()]
                if vals:
                    parts.append(" | ".join(vals))
                if len(parts) > 20000:
                    break
        wb.close()
    elif kind == "xls":
        try:
            import xlrd
            wb = xlrd.open_workbook(lp(path))
            for sh in wb.sheets():
                parts.append(f"[{sh.name}]")
                for r in range(min(sh.nrows, 20000)):
                    vals = [str(v) for v in sh.row_values(r) if str(v).strip()]
                    if vals:
                        parts.append(" | ".join(vals))
        except Exception:  # noqa: BLE001
            res["warnings"].append(_w("xls_unread", "yellow", "Не удалось прочитать .xls"))
    elif kind == "ods":
        with zipfile.ZipFile(lp(path)) as z:
            xml = z.read("content.xml").decode("utf-8", "replace")
        xml = re.sub(r"</table:table-cell>", " | ", xml)
        xml = re.sub(r"</table:table-row>", "\n", xml)
        parts.append(re.sub(r"<[^>]+>", "", xml))
    else:
        parts.append(decode_text(Path(lp(path)).read_bytes()))
    text = "\n".join(parts)
    res["pages"] = [_page(text, "text", 1.0, header=_head(text))]
    res["page_count"] = 1


# --------------------------------------------------------------------------- письма и архивы

def _safe_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name or "вложение").strip(" .")
    return name[:120] or "вложение"


def _eml(path: Path, res: dict, temp_root: Path | None) -> None:
    data = Path(lp(path)).read_bytes()
    msg = email.message_from_bytes(data, policy=email.policy.default)
    meta = res["meta"]
    meta["email_from"] = str(msg.get("From", ""))
    meta["email_to"] = str(msg.get("To", ""))
    meta["email_subject"] = str(msg.get("Subject", ""))
    meta["email_date"] = str(msg.get("Date", ""))
    try:
        d = email.utils.parsedate_to_datetime(meta["email_date"])
        meta["email_date_iso"] = d.date().isoformat()
    except Exception:  # noqa: BLE001
        pass
    body = ""
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is not None:
        body = part.get_content()
        if part.get_content_type() == "text/html":
            body = re.sub(r"<[^>]+>", " ", body)
    head = f"От: {meta['email_from']}\nКому: {meta['email_to']}\nДата: {meta['email_date']}\nТема: {meta['email_subject']}"
    res["pages"] = [_page(head + "\n\n" + body, "text", 1.0, header=head)]
    res["page_count"] = 1
    out_dir = None
    for att in msg.iter_attachments():
        fn = _safe_name(att.get_filename() or "вложение")
        if out_dir is None:
            out_dir = Path(lp((temp_root or new_temp("eml")) / ("письмо_" + _safe_name(path.stem)[:40]), 10 ** 6))
            out_dir.mkdir(parents=True, exist_ok=True)
        target = _unique(out_dir / fn)
        target.write_bytes(att.get_payload(decode=True) or b"")
        res["derived"].append(str(target))
    meta["email_attachments"] = len(res["derived"])


def _msg(path: Path, res: dict, temp_root: Path | None) -> None:
    import extract_msg
    m = extract_msg.Message(lp(path))
    meta = res["meta"]
    meta["email_from"] = m.sender or ""
    meta["email_to"] = m.to or ""
    meta["email_subject"] = m.subject or ""
    meta["email_date"] = str(m.date or "")
    try:
        meta["email_date_iso"] = m.date.date().isoformat()
    except Exception:  # noqa: BLE001
        pass
    head = f"От: {meta['email_from']}\nКому: {meta['email_to']}\nДата: {meta['email_date']}\nТема: {meta['email_subject']}"
    body = m.body or ""
    res["pages"] = [_page(head + "\n\n" + body, "text", 1.0, header=head)]
    res["page_count"] = 1
    out_dir = None
    for att in m.attachments:
        fn = _safe_name(getattr(att, "longFilename", None) or getattr(att, "shortFilename", None) or "вложение")
        data = getattr(att, "data", None)
        if not isinstance(data, (bytes, bytearray)):
            continue
        if out_dir is None:
            out_dir = Path(lp((temp_root or new_temp("msg")) / ("письмо_" + _safe_name(path.stem)[:40]), 10 ** 6))
            out_dir.mkdir(parents=True, exist_ok=True)
        target = _unique(out_dir / fn)
        target.write_bytes(data)
        res["derived"].append(str(target))
    m.close()
    meta["email_attachments"] = len(res["derived"])


def _unique(p: Path) -> Path:
    if not p.exists():
        return p
    i = 2
    while True:
        c = p.with_name(f"{p.stem}_{i}{p.suffix}")
        if not c.exists():
            return c
        i += 1


MAX_UNPACK = 4 * 1024 ** 3
MAX_RATIO = 200


def _archive(path: Path, res: dict, kind: str, passwords: list[str], temp_root: Path | None) -> None:
    """Распаковка архива с защитой от «..», абсолютных путей и архивных бомб."""
    out_dir = Path(lp((temp_root or new_temp("arc")) / ("архив_" + _safe_name(path.stem)[:40]), 10 ** 6))
    out_dir.mkdir(parents=True, exist_ok=True)
    total = 0
    names = []
    if kind == "zip":
        with zipfile.ZipFile(lp(path)) as z:
            encrypted = any(i.flag_bits & 0x1 for i in z.infolist())
            pwd = None
            if encrypted:
                for pw in passwords:
                    try:
                        z.setpassword(pw.encode("utf-8"))
                        z.testzip()
                        pwd = pw
                        break
                    except Exception:  # noqa: BLE001
                        continue
                if pwd is None:
                    res["warnings"].append(_w("arc_password", "red", "Архив защищён паролем — укажите пароль"))
                    res["meta"]["encrypted"] = True
                    return
            comp_size = sum(i.compress_size for i in z.infolist()) or 1
            uncomp = sum(i.file_size for i in z.infolist())
            if uncomp > MAX_UNPACK or uncomp / comp_size > MAX_RATIO and uncomp > 200 * 1024 ** 2:
                res["warnings"].append(_w("arc_bomb", "red", "Архив слишком большой после распаковки — пропущен (защита)"))
                return
            for info in z.infolist():
                name = info.filename
                if not (info.flag_bits & 0x800):
                    try:
                        name = name.encode("cp437").decode("cp866")
                    except (UnicodeEncodeError, UnicodeDecodeError):
                        pass
                if info.is_dir():
                    continue
                safe = _safe_member(name)
                if not safe:
                    res["warnings"].append(_w("arc_path", "yellow", f"Небезопасный путь в архиве пропущен: {name[:80]}"))
                    continue
                target = out_dir / safe
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info, pwd=pwd.encode() if pwd else None) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                total += info.file_size
                names.append(str(target))
    elif kind == "7z":
        try:
            import py7zr
        except Exception:  # noqa: BLE001
            res["warnings"].append(_w("arc_7z", "yellow", "Архивы 7z не поддерживаются в этой сборке"))
            return
        pw = passwords[0] if passwords else None
        try:
            with py7zr.SevenZipFile(lp(path), "r", password=pw) as z:
                if z.needs_password() and not pw:
                    res["warnings"].append(_w("arc_password", "red", "Архив защищён паролем — укажите пароль"))
                    return
                files = [f for f in z.list() if not f.is_directory]
                if sum(f.uncompressed for f in files) > MAX_UNPACK:
                    res["warnings"].append(_w("arc_bomb", "red", "Архив слишком большой после распаковки — пропущен"))
                    return
                targets = [f.filename for f in files if _safe_member(f.filename)]
                z.extract(path=out_dir, targets=targets)
                names = [str(out_dir / _safe_member(t)) for t in targets]
        except Exception as e:  # noqa: BLE001
            res["warnings"].append(_w("arc_err", "red", f"Архив 7z не распакован: {type(e).__name__}"))
            return
    elif kind == "rar":
        unrar = shutil.which("unrar") or shutil.which("UnRAR.exe")
        from .paths import resource
        bundled = resource("tools", "UnRAR.exe")
        if bundled.exists():
            unrar = str(bundled)
        if not unrar:
            res["warnings"].append(_w("arc_rar", "yellow", "Архив RAR: распаковщик не найден — распакуйте вручную"))
            return
        try:
            args = [unrar, "x", "-y", "-o+", f"-p{passwords[0]}" if passwords else "-p-", lp(path), str(out_dir) + os.sep]
            subprocess.run(args, capture_output=True, timeout=600, creationflags=0x08000000 if IS_WIN else 0)
            for root, _dirs, files in os.walk(out_dir):
                for fn in files:
                    full = Path(root) / fn
                    if _safe_member(str(full.relative_to(out_dir))):
                        names.append(str(full))
        except Exception as e:  # noqa: BLE001
            res["warnings"].append(_w("arc_err", "red", f"Архив RAR не распакован: {type(e).__name__}"))
            return
    res["derived"] = names
    res["meta"]["archive_files"] = len(names)
    res["meta"]["archive_dir"] = str(out_dir)
    res["pages"] = [_page("Архив: " + "; ".join(Path(n).name for n in names[:200]), "text", 1.0)]
    res["page_count"] = 0


def _safe_member(name: str) -> str | None:
    n = name.replace("\\", "/")
    if n.startswith("/") or re.match(r"^[A-Za-z]:", n):
        return None
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts) or not parts:
        return None
    return "/".join(_safe_name(p) for p in parts)


def _media(path: Path, res: dict) -> None:
    meta = res["meta"]
    meta["media"] = True
    dur = _mp4_duration(path)
    if dur:
        meta["duration_sec"] = round(dur, 1)
    res["page_count"] = 0
    size = meta.get("size", 0)
    if size > 100 * 1024 ** 2:
        res["warnings"].append(_w("media_big", "yellow", f"Большой медиафайл ({size / 1024 ** 2:.0f} МБ) — проверьте лимиты загрузки"))


def _mp4_duration(path: Path) -> float | None:
    """Длительность MP4/MOV по атому mvhd (без сторонних программ)."""
    try:
        with open(lp(path), "rb") as f:
            data = f.read(8 * 1024 * 1024)
        i = data.find(b"mvhd")
        if i < 0:
            return None
        ver = data[i + 4]
        if ver == 1:
            ts = int.from_bytes(data[i + 24:i + 28], "big")
            dur = int.from_bytes(data[i + 28:i + 36], "big")
        else:
            ts = int.from_bytes(data[i + 16:i + 20], "big")
            dur = int.from_bytes(data[i + 20:i + 24], "big")
        return dur / ts if ts else None
    except Exception:  # noqa: BLE001
        return None


def ocr_more_pages(path: Path, cached: dict, pages: list[int] | None = None, timeout: int = 120) -> dict:
    """Дораспознать страницы, пропущенные в режиме «быстро» (по запросу)."""
    kind = cached.get("kind")
    if kind == "pdf":
        import pymupdf as fitz
        doc = fitz.open(lp(path))
        for i, entry in enumerate(cached.get("pages", [])):
            if (pages is None or i in pages) and entry.get("source") == "pending_ocr":
                _ocr_pdf_page(doc[i], entry, timeout)
                entry.update(_page_stats(doc[i]))
        doc.close()
    elif kind in IMAGE_KINDS:
        im = Image.open(lp(path))
        for i, entry in enumerate(cached.get("pages", [])):
            if (pages is None or i in pages) and entry.get("source") == "pending_ocr":
                im.seek(i)
                fr = im.copy()
                fr.load()
                _fill_from_ocr(entry, ocr.ocr_image(fr, timeout=timeout), 1.0)
    return cached


def page_image(path: Path, kind: str, page: int, dpi: int = 110) -> Image.Image | None:
    """Изображение страницы для предпросмотра и проверок."""
    try:
        if kind == "pdf":
            import pymupdf as fitz
            doc = fitz.open(lp(path))
            pg = doc[page]
            pix = pg.get_pixmap(dpi=dpi)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples) if pix.n == 3 else Image.frombytes(
                "RGBA" if pix.n == 4 else "L", (pix.width, pix.height), pix.samples)
            doc.close()
            return img
        if kind in IMAGE_KINDS:
            im = Image.open(lp(path))
            if getattr(im, "n_frames", 1) > 1:
                im.seek(page)
            im = ImageOps.exif_transpose(im.copy())
            im.load()
            return im
    except Exception:  # noqa: BLE001
        return None
    return None


def to_bytes_png(img: Image.Image) -> bytes:
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()
