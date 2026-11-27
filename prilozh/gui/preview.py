"""Встроенный просмотр PDF, изображений и текста: масштаб, поворот, листание, миниатюры,
подсветка найденных номера и даты (по тексту PDF или по словам распознавания)."""
from __future__ import annotations

import os
from pathlib import Path

import pymupdf as fitz
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QImageReader, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit, QScrollArea,
                               QSplitter, QToolButton, QVBoxLayout, QWidget)

from .. import extract
from ..paths import lp
from ..textnorm import norm_number
from .common import open_path, tr


class PreviewWidget(QWidget):
    ocrRequested = Signal(str)   # хэш файла — дораспознать страницы

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path: str | None = None
        self.kind = ""
        self.page = 0
        self.pages = 0
        self.zoom = 1.0
        self.fit = True
        self.rotation = 0
        self.terms: list[str] = []
        self.cached: dict | None = None
        self.file_hash = ""
        self.page_subset: list[int] | None = None
        self._doc = None

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel(tr("Предпросмотр"))
        self.title.setStyleSheet("font-weight:600")
        self.title.setMinimumWidth(10)
        self.btn_prev = self._tb("◀", "Предыдущая страница (PgUp)", lambda: self.go(self.page - 1))
        self.lbl_page = QLabel("")
        self.btn_next = self._tb("▶", "Следующая страница (PgDn)", lambda: self.go(self.page + 1))
        self.btn_zoom_out = self._tb("−", "Уменьшить", lambda: self.set_zoom(self.zoom / 1.2))
        self.btn_fit = self._tb("⤢", "По ширине", self.fit_width)
        self.btn_zoom_in = self._tb("+", "Увеличить", lambda: self.set_zoom(self.zoom * 1.2))
        self.btn_rot = self._tb("⟳", "Повернуть на 90°", self.rotate)
        self.btn_text = self._tb("T", "Показать распознанный текст рядом с изображением", self.toggle_text)
        self.btn_text.setCheckable(True)
        self.btn_thumbs = self._tb("▦", "Миниатюры страниц", self.toggle_thumbs)
        self.btn_thumbs.setCheckable(True)
        self.btn_ocr = self._tb("OCR", "Распознать все страницы файла", lambda: self.ocrRequested.emit(self.file_hash))
        self.btn_open = self._tb("↗", "Открыть в системной программе", self.open_external)
        for w in (self.title,):
            bar.addWidget(w, 1)
        for w in (self.btn_prev, self.lbl_page, self.btn_next, self.btn_zoom_out, self.btn_fit, self.btn_zoom_in,
                  self.btn_rot, self.btn_thumbs, self.btn_text, self.btn_ocr, self.btn_open):
            bar.addWidget(w)

        self.thumbs = QListWidget()
        self.thumbs.setViewMode(QListWidget.IconMode)
        self.thumbs.setIconSize(QSize(80, 110))
        self.thumbs.setFlow(QListWidget.TopToBottom)
        self.thumbs.setMaximumWidth(120)
        self.thumbs.setMovement(QListWidget.Static)
        self.thumbs.currentRowChanged.connect(lambda r: self.go(r) if r >= 0 and r != self.page else None)
        self.thumbs.hide()

        self.scroll = QScrollArea()
        self.scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.canvas = QLabel()
        self.canvas.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.scroll.setWidget(self.canvas)
        self.scroll.setWidgetResizable(False)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.hide()

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.thumbs)
        split.addWidget(self.scroll)
        split.addWidget(self.text)
        split.setStretchFactor(1, 3)
        split.setStretchFactor(2, 2)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(split, 1)
        self.info = QLabel("")
        self.info.setObjectName("hint")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        self.clear()

    def _tb(self, text, tip, slot):
        b = QToolButton()
        b.setText(text)
        b.setToolTip(tr(tip))
        b.setAutoRaise(True)
        b.clicked.connect(slot)
        return b

    # ------------------------------------------------------------------ загрузка
    def clear(self, message: str = "Выберите документ или файл, чтобы увидеть его здесь") -> None:
        self.path = None
        self._close_doc()
        self.canvas.setText(tr(message))
        self.canvas.adjustSize()
        self.title.setText(tr("Предпросмотр"))
        self.lbl_page.setText("")
        self.text.setPlainText("")
        self.info.setText("")
        self.thumbs.clear()

    def _close_doc(self):
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:  # noqa: BLE001
                pass
            self._doc = None

    def show_file(self, path: str, kind: str = "", terms: list[str] | None = None, cached: dict | None = None,
                  file_hash: str = "", pages: list[int] | None = None, title: str = "") -> None:
        self._close_doc()
        self.path = path
        self.kind = kind or extract.detect_kind(Path(path))
        self.terms = [t for t in (terms or []) if t]
        self.cached = cached
        self.file_hash = file_hash
        self.page_subset = pages
        self.rotation = 0
        self.title.setText(title or os.path.basename(path))
        self.title.setToolTip(path)
        self.pages = 0
        self.page = pages[0] if pages else 0
        try:
            if self.kind == "pdf":
                self._doc = fitz.open(lp(path))
                if self._doc.needs_pass:
                    self.canvas.setText(tr("PDF защищён паролем"))
                    self.canvas.adjustSize()
                    return
                self.pages = self._doc.page_count
            elif self.kind in extract.IMAGE_KINDS:
                r = QImageReader(lp(path))
                self.pages = max(1, r.imageCount())
            else:
                self.pages = 1
        except Exception as e:  # noqa: BLE001
            self.canvas.setText(tr("Не удалось открыть файл: ") + type(e).__name__)
            self.canvas.adjustSize()
            return
        self.fit = True
        self._fill_thumbs()
        self.render()

    def _fill_thumbs(self):
        self.thumbs.clear()
        if not self.btn_thumbs.isChecked() or self.kind != "pdf" or not self._doc:
            return
        for i in range(min(self.pages, 300)):
            pix = self._doc[i].get_pixmap(dpi=12)
            img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888 if pix.n == 3 else QImage.Format_Grayscale8).copy()
            it = QListWidgetItem(QIcon(QPixmap.fromImage(img)), str(i + 1))
            if self.page_subset and i not in self.page_subset:
                it.setForeground(QColor("#999"))
            self.thumbs.addItem(it)

    # ------------------------------------------------------------------ отрисовка
    def go(self, p: int) -> None:
        if self.pages <= 0:
            return
        p = max(0, min(self.pages - 1, p))
        if p != self.page:
            self.page = p
            self.render()

    def set_zoom(self, z: float) -> None:
        self.fit = False
        self.zoom = max(0.2, min(5.0, z))
        self.render()

    def fit_width(self) -> None:
        self.fit = True
        self.render()

    def rotate(self) -> None:
        self.rotation = (self.rotation + 90) % 360
        self.render()

    def toggle_text(self) -> None:
        self.text.setVisible(self.btn_text.isChecked())
        self.render()

    def toggle_thumbs(self) -> None:
        self.thumbs.setVisible(self.btn_thumbs.isChecked())
        self._fill_thumbs()

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        if self.fit and self.path:
            self.render()

    def _page_cache(self) -> dict:
        if self.cached:
            pages = self.cached.get("pages", [])
            if self.page < len(pages):
                return pages[self.page]
        return {}

    def render(self) -> None:
        if not self.path:
            return
        self.lbl_page.setText(f"{self.page + 1} / {self.pages}" if self.pages > 1 else "")
        self.btn_prev.setEnabled(self.page > 0)
        self.btn_next.setEnabled(self.page < self.pages - 1)
        pc = self._page_cache()
        self.btn_ocr.setVisible(bool(self.cached) and any(p.get("source") == "pending_ocr" for p in self.cached.get("pages", [])))
        avail_w = max(200, self.scroll.viewport().width() - 24)
        pm: QPixmap | None = None
        try:
            if self.kind == "pdf" and self._doc:
                page = self._doc[self.page]
                w_pt = page.rect.width if self.rotation in (0, 180) else page.rect.height
                z = avail_w / w_pt if self.fit else self.zoom
                self.zoom = z
                pix = page.get_pixmap(matrix=fitz.Matrix(z, z).prerotate(self.rotation), alpha=False)
                img = QImage(pix.samples, pix.width, pix.height, pix.stride,
                             QImage.Format_RGB888 if pix.n == 3 else QImage.Format_Grayscale8).copy()
                pm = QPixmap.fromImage(img)
                rects = []
                if self.terms and self.rotation == 0:
                    for t in self.terms:
                        try:
                            for r in page.search_for(t):
                                rects.append((r.x0 * z, r.y0 * z, r.width * z, r.height * z))
                        except Exception:  # noqa: BLE001
                            pass
                    if not rects and pc.get("words"):
                        k = z * 72 / 300.0
                        rects = self._word_rects(pc["words"], k)
                self._highlight(pm, rects)
            elif self.kind in extract.IMAGE_KINDS:
                r = QImageReader(lp(self.path))
                r.setAutoTransform(True)
                if self.page:
                    r.jumpToImage(self.page)
                img = r.read()
                if img.isNull():
                    raise ValueError(r.errorString())
                if self.rotation:
                    img = img.transformed(QTransform().rotate(self.rotation))
                z = avail_w / img.width() if self.fit else self.zoom
                self.zoom = z
                scaled = img.scaled(int(img.width() * z), int(img.height() * z), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                pm = QPixmap.fromImage(scaled)
                if self.terms and self.rotation == 0 and pc.get("words"):
                    self._highlight(pm, self._word_rects(pc["words"], z))
            else:
                self.canvas.setText("")
                self.text.show()
                self.text.setPlainText(self._text_for_nonvisual())
                self.canvas.adjustSize()
                return
        except Exception as e:  # noqa: BLE001
            self.canvas.setText(tr("Не удалось показать страницу: ") + str(e)[:120])
            self.canvas.adjustSize()
            return
        self.canvas.setPixmap(pm)
        self.canvas.resize(pm.size())
        if self.text.isVisible():
            self.text.setPlainText(pc.get("text") or tr("(текст страницы не извлечён — нажмите «OCR»)"))
        src = pc.get("source", "")
        q = pc.get("quality")
        extra = []
        if src == "ocr":
            extra.append(tr("распознано") + (f", качество {q:.0%}" if q is not None else ""))
        elif src == "pending_ocr":
            extra.append(tr("страница не распознана (режим «быстро»)"))
        if self.page_subset and self.page not in self.page_subset:
            extra.append(tr("страница вне выбранного документа"))
        self.info.setText(" · ".join(extra))

    def _word_rects(self, words: list, k: float) -> list:
        out = []
        keys = [norm_number(t) for t in self.terms]
        for w in words:
            t, x, y, ww, hh = w
            nt = norm_number(t)
            if not nt:
                continue
            for key in keys:
                if key and (nt == key or (len(key) >= 3 and key in nt) or (len(nt) >= 4 and nt in key)):
                    out.append((x * k, y * k, ww * k, hh * k))
                    break
        return out

    @staticmethod
    def _highlight(pm: QPixmap, rects: list) -> None:
        if not rects:
            return
        p = QPainter(pm)
        p.setPen(QColor(230, 120, 0, 220))
        p.setBrush(QColor(255, 214, 0, 90))
        for x, y, w, h in rects:
            p.drawRect(int(x) - 2, int(y) - 2, int(w) + 4, int(h) + 4)
        p.end()

    def _text_for_nonvisual(self) -> str:
        if self.cached:
            return "\n\n".join(p.get("text", "") for p in self.cached.get("pages", []))[:200000] or tr("(текст не извлечён)")
        try:
            res = extract.extract_file(Path(self.path), mode="fast")
            return "\n\n".join(p.get("text", "") for p in res.get("pages", []))[:200000]
        except Exception as e:  # noqa: BLE001
            return tr("Не удалось прочитать файл: ") + type(e).__name__

    def open_external(self) -> None:
        if self.path:
            open_path(self.path)

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key_PageDown:
            self.go(self.page + 1)
        elif e.key() == Qt.Key_PageUp:
            self.go(self.page - 1)
        else:
            super().keyPressEvent(e)
