"""Офлайн-распознавание текста (Tesseract 5, rus+kaz+eng) с подготовкой изображения."""
from __future__ import annotations

import csv
import io
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

from .paths import IS_WIN, resource

LANGS = "rus+kaz+eng"
_TESS: tuple[str, str | None] | None = None


def tesseract_cmd() -> tuple[str, str | None]:
    """Путь к tesseract и папке tessdata (комплект программы → системный)."""
    global _TESS
    if _TESS:
        return _TESS
    exe = "tesseract.exe" if IS_WIN else "tesseract"
    bundled = resource("tesseract", exe)
    if bundled.exists():
        _TESS = (str(bundled), ascii_tessdata(str(resource("tesseract", "tessdata"))))
    else:
        found = shutil.which("tesseract")
        _TESS = (found or "", None)
    return _TESS


def _is_ascii(p: str) -> bool:
    try:
        p.encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def ascii_tessdata(path: str) -> str:
    """Tesseract на Windows не открывает языковые файлы по пути с кириллицей (папка «ПриложенияКИску»,
    рабочий стол пользователя «Александр»…). Даём ему путь только из латиницы: короткое имя 8.3 или копию
    языковых данных в общей папке C:\\ProgramData (один раз)."""
    if not IS_WIN or _is_ascii(path):
        return path
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024)
        if n and _is_ascii(buf.value) and os.path.isdir(buf.value):
            return buf.value
    except Exception:  # noqa: BLE001
        pass
    import shutil as _sh
    src = Path(path)
    for base in (os.environ.get("PROGRAMDATA"), os.environ.get("PUBLIC"), os.environ.get("SystemDrive", "C:") + "\\",
                 os.environ.get("TEMP"), os.environ.get("TMP")):
        if not base or not _is_ascii(base):
            continue
        dst = Path(base) / "PrilozheniyaKIsku" / "tessdata"
        try:
            dst.mkdir(parents=True, exist_ok=True)
            for f in src.glob("*.traineddata"):
                t = dst / f.name
                if not t.exists() or t.stat().st_size != f.stat().st_size:
                    tmp = t.with_suffix(".tmp")
                    _sh.copyfile(f, tmp)
                    os.replace(tmp, t)
            return str(dst)
        except OSError:
            continue
    return path


def available() -> bool:
    return bool(tesseract_cmd()[0])


def available_langs() -> str:
    cmd, tessdata = tesseract_cmd()
    if not cmd:
        return ""
    want = LANGS.split("+")
    have = []
    try:
        env = _env(tessdata)
        out = subprocess.run([cmd, "--list-langs"], capture_output=True, text=True, timeout=20, env=env,
                             creationflags=_NOWINDOW).stdout
        langs = set(out.split())
        have = [l for l in want if l in langs]
    except Exception:
        have = ["rus", "eng"]
    return "+".join(have) or "eng"


_NOWINDOW = 0x08000000 if IS_WIN else 0
_LANGS_CACHE: str | None = None


def _env(tessdata: str | None, threads: int | None = None) -> dict:
    env = dict(os.environ)
    if tessdata:
        env["TESSDATA_PREFIX"] = tessdata
    env["OMP_THREAD_LIMIT"] = str(threads or 1)
    return env


@dataclass
class OcrWord:
    text: str
    conf: float
    box: tuple[int, int, int, int]   # x, y, w, h (в пикселях подготовленного изображения)
    line_key: tuple


@dataclass
class OcrResult:
    text: str = ""
    conf: float = 0.0
    quality: float = 0.0
    words: list[OcrWord] = field(default_factory=list)
    rotation: int = 0
    width: int = 0
    height: int = 0
    scale: float = 1.0      # подготовленное изображение / исходное
    error: str = ""

    @property
    def poor(self) -> bool:
        return self.quality < 0.45 and len(self.words) >= 15


def prepare(img: Image.Image, target_dpi: int = 300, src_dpi: int | None = None) -> tuple[Image.Image, float]:
    """Серый, увеличение до ~300 dpi, автоконтраст, выравнивание наклона."""
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("L", "RGB"):
        img = img.convert("RGB")
    g = img.convert("L")
    scale = 1.0
    longest = max(g.size)
    # метаданные DPI ненадёжны (фото с телефона: 72 dpi) — ориентируемся на размер изображения
    if longest < 2200:
        scale = min(3.0, 2400 / max(1, longest))
    elif longest > 5000:
        scale = 4200 / longest
    if scale != 1.0:
        g = g.resize((int(g.width * scale), int(g.height * scale)), Image.LANCZOS)
    g = _stretch(g)
    g, _angle = deskew(g)
    return g, scale


def _stretch(g: Image.Image) -> Image.Image:
    """Мягкое повышение контраста: только если изображение блёклое (тёмный фон, серый текст)."""
    try:
        import numpy as np
    except Exception:  # noqa: BLE001
        return g
    a = np.asarray(g)
    lo, hi = float(np.percentile(a, 0.2)), float(np.percentile(a, 99.0))
    if hi - lo >= 140 or hi - lo < 10:
        return g
    lut = [max(0, min(255, int((v - lo) * 255.0 / (hi - lo)))) for v in range(256)]
    return g.point(lut)


def deskew(g: Image.Image) -> tuple[Image.Image, float]:
    try:
        import cv2
        import numpy as np
    except Exception:
        return g, 0.0
    arr = np.array(g)
    small = cv2.resize(arr, None, fx=0.5, fy=0.5) if max(arr.shape) > 2000 else arr
    _, th = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    coords = cv2.findNonZero(th)
    if coords is None or len(coords) < 500:
        return g, 0.0
    # угол по строкам текста: проекционный профиль на нескольких углах
    best, best_angle = -1.0, 0.0
    h, w = th.shape
    center = (w // 2, h // 2)
    for angle in [a / 2 for a in range(-16, 17)]:
        M = cv2.getRotationMatrix2D(center, angle, 1.0)
        rot = cv2.warpAffine(th, M, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
        prof = rot.sum(axis=1).astype("float64")
        score = float(((prof[1:] - prof[:-1]) ** 2).sum())
        if score > best:
            best, best_angle = score, angle
    if abs(best_angle) < 0.5:
        return g, 0.0
    return g.rotate(best_angle, resample=Image.BICUBIC, expand=True, fillcolor=255), best_angle


def _run_tsv(img: Image.Image, psm: int = 3, timeout: int = 120) -> list[dict]:
    cmd, tessdata = tesseract_cmd()
    global _LANGS_CACHE
    if _LANGS_CACHE is None:
        _LANGS_CACHE = available_langs()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    args = [cmd, "stdin", "stdout", "-l", _LANGS_CACHE, "--psm", str(psm), "-c", "preserve_interword_spaces=1",
            "-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=0"]
    p = subprocess.run(args, input=buf.getvalue(), capture_output=True, timeout=timeout, env=_env(tessdata),
                       creationflags=_NOWINDOW)
    out = p.stdout.decode("utf-8", errors="replace")
    rows = []
    reader = csv.reader(io.StringIO(out), delimiter="\t", quoting=csv.QUOTE_NONE)
    header = next(reader, None)
    if not header:
        return rows
    for r in reader:
        if len(r) < 12:
            continue
        rows.append(dict(zip(header, r)))
    return rows


def osd_rotation(img: Image.Image, timeout: int = 60) -> int:
    cmd, tessdata = tesseract_cmd()
    buf = io.BytesIO()
    im = img.copy()
    if max(im.size) > 2500:
        im.thumbnail((2500, 2500))
    im.save(buf, format="PNG")
    try:
        p = subprocess.run([cmd, "stdin", "stdout", "--psm", "0"], input=buf.getvalue(), capture_output=True,
                           timeout=timeout, env=_env(tessdata), creationflags=_NOWINDOW)
        m = re.search(r"Rotate:\s*(\d+)", p.stdout.decode("utf-8", "replace"))
        c = re.search(r"Orientation confidence:\s*([\d.]+)", p.stdout.decode("utf-8", "replace"))
        if m and (not c or float(c.group(1)) > 1.5):
            return int(m.group(1)) % 360
    except Exception:
        pass
    return 0


_WORD_OK = re.compile(r"^(?:[А-Яа-яЁё]{3,}|[A-Za-z]{3,}|[А-Яа-яӘәҒғҚқҢңӨөҰұҮүҺһІі]{3,}|\d[\d./,-]*)$")


def _quality(words: list[OcrWord]) -> tuple[float, float]:
    if not words:
        return 0.0, 0.0
    confs = [w.conf for w in words if w.conf >= 0]
    mean_conf = sum(confs) / len(confs) if confs else 0.0
    toks = [re.sub(r"^[^\w№]+|[^\w]+$", "", w.text) for w in words]
    toks = [t for t in toks if t]
    if not toks:
        return 0.0, mean_conf
    good = sum(1 for t in toks if _WORD_OK.match(t) and (not t.isalpha() or re.search(r"[аеёиоуыэюяaeiouәөұүі]", t.lower())))
    ratio = good / len(toks)
    return 0.5 * (mean_conf / 100.0) + 0.5 * ratio, mean_conf


def _words_from_rows(rows: list[dict]) -> list[OcrWord]:
    words = []
    for r in rows:
        if r.get("level") != "5":
            continue
        t = (r.get("text") or "").strip()
        if not t:
            continue
        try:
            conf = float(r.get("conf", -1))
            box = (int(r["left"]), int(r["top"]), int(r["width"]), int(r["height"]))
            key = (int(r["block_num"]), int(r["par_num"]), int(r["line_num"]))
        except (KeyError, ValueError):
            continue
        words.append(OcrWord(t, conf, box, key))
    return words


def words_to_text(words: list[OcrWord]) -> str:
    lines: list[str] = []
    cur_key = None
    cur: list[str] = []
    last_par = None
    for w in words:
        if w.line_key != cur_key:
            if cur:
                lines.append(" ".join(cur))
            if last_par is not None and w.line_key[:2] != last_par:
                lines.append("")
            cur, cur_key, last_par = [], w.line_key, w.line_key[:2]
        cur.append(w.text)
    if cur:
        lines.append(" ".join(cur))
    return "\n".join(lines).strip()


def ocr_image(img: Image.Image, src_dpi: int | None = None, timeout: int = 120, try_hard: bool = True) -> OcrResult:
    if not available():
        return OcrResult(error="Модуль распознавания (Tesseract) не найден")
    try:
        g, scale = prepare(img, src_dpi=src_dpi)
        rows = _run_tsv(g, 3, timeout)
        words = _words_from_rows(rows)
        q, conf = _quality(words)
        res = OcrResult(words_to_text(words), conf, q, words, 0, g.width, g.height, scale)
        if try_hard and (q < 0.55 or len(words) < 8):
            rot = osd_rotation(g)
            if rot:
                g2 = g.rotate(-rot, expand=True, fillcolor=255)
                words2 = _words_from_rows(_run_tsv(g2, 3, timeout))
                q2, conf2 = _quality(words2)
                if q2 > q:
                    res = OcrResult(words_to_text(words2), conf2, q2, words2, rot, g2.width, g2.height, scale)
                    g = g2
            if res.quality < 0.45:
                # повтор с другими настройками: бинаризация и разметка одним блоком
                bw = g.point(lambda p: 255 if p > 160 else 0)
                words3 = _words_from_rows(_run_tsv(bw, 6, timeout))
                q3, conf3 = _quality(words3)
                if q3 > res.quality:
                    res = OcrResult(words_to_text(words3), conf3, q3, words3, res.rotation, bw.width, bw.height, scale)
        return res
    except subprocess.TimeoutExpired:
        return OcrResult(error="Превышено время распознавания страницы")
    except Exception as e:  # noqa: BLE001
        return OcrResult(error=f"Ошибка распознавания: {e}")


def ocr_columns(img: Image.Image, src_dpi: int | None = None, timeout: int = 120) -> tuple[OcrResult, OcrResult] | None:
    """Двуязычный документ в две колонки: распознать левую и правую половины отдельно."""
    w, h = img.size
    if w < h * 0.6:
        left = img.crop((0, 0, w // 2, h))
        right = img.crop((w // 2, 0, w, h))
        return ocr_image(left, src_dpi, timeout, try_hard=False), ocr_image(right, src_dpi, timeout, try_hard=False)
    return None


def text_quality(text: str) -> float:
    """Оценка качества уже извлечённого текста (для «мусорного» текстового слоя PDF)."""
    toks = re.findall(r"\S+", text)
    if len(toks) < 5:
        return 0.0 if not toks else 0.5
    bad_chars = len(re.findall(r"[�-]|[ÃÐÑÂ][\x80-\xbf]?", text))
    if bad_chars > len(text) * 0.02:
        return 0.1
    good = sum(1 for t in toks if _WORD_OK.match(re.sub(r"^[^\w№]+|[^\w]+$", "", t) or "-"))
    return good / len(toks)


def load_image(path: str) -> Image.Image:
    from .paths import lp
    im = Image.open(lp(path))
    im.load()
    return im


def image_dpi(img: Image.Image) -> int | None:
    dpi = img.info.get("dpi")
    if dpi and isinstance(dpi, tuple) and dpi[0] and dpi[0] > 50:
        return int(dpi[0])
    return None


def is_available_message() -> str:
    cmd, tessdata = tesseract_cmd()
    if not cmd:
        return "Tesseract не найден — сканы и фото не будут распознаваться"
    return f"Tesseract: {Path(cmd).name}, языки: {available_langs()}"
