"""Шаг 2. Анализ: прогресс индексации (найдено / прочитано / OCR / ошибки), оставшееся время, пауза и отмена,
таблица файлов с состояниями; переход дальше без ожидания конца."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QProgressBar, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ..common import big, button, hint, human_size, tr

KIND_NAMES = {"pdf": "PDF", "docx": "Word", "doc": "Word (старый)", "rtf": "RTF", "odt": "ODT", "xlsx": "Excel", "xls": "Excel",
              "csv": "CSV", "jpg": "фото", "png": "изобр.", "tiff": "TIFF", "heic": "HEIC", "bmp": "BMP", "gif": "GIF",
              "webp": "WEBP", "txt": "текст", "eml": "письмо", "msg": "письмо", "zip": "архив", "7z": "архив", "rar": "архив",
              "video": "видео", "audio": "аудио", "sig": "ЭЦП", "empty": "пустой", "corrupt": "повреждён", "cloud": "в облаке",
              "locked": "занят", "error": "ошибка", "unknown": "?"}


class AnalysisPage(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.t0 = 0.0
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.addWidget(big(tr("Анализ")))
        root.addWidget(hint(tr("Программа читает основной документ и каждый файл папок, распознаёт сканы (rus+kaz+eng) и сохраняет результат в кэш. "
                               "Повторно обрабатываются только новые и изменённые файлы. Можно перейти к следующему шагу, не дожидаясь конца.")))
        g = QGroupBox(tr("Ход обработки"))
        gl = QGridLayout(g)
        self.lbl_main = QLabel(tr("Основной документ: —"))
        gl.addWidget(self.lbl_main, 0, 0, 1, 4)
        self.bar = QProgressBar()
        gl.addWidget(self.bar, 1, 0, 1, 4)
        self.lbl_counts = QLabel("")
        gl.addWidget(self.lbl_counts, 2, 0, 1, 2)
        self.lbl_eta = QLabel("")
        gl.addWidget(self.lbl_eta, 2, 2, 1, 2, Qt.AlignRight)
        self.lbl_cur = QLabel("")
        self.lbl_cur.setObjectName("hint")
        gl.addWidget(self.lbl_cur, 3, 0, 1, 4)
        btns = QHBoxLayout()
        self.btn_pause = button("Пауза", "Приостановить обработку", self.toggle_pause)
        self.btn_cancel = button("Отмена", "Прервать обработку (уже прочитанное сохранится в кэше)", self.cancel, danger=True)
        self.btn_next = button("К реестру  ▶", "Перейти к шагу 3", lambda: self.mw.go_step(2), primary=True)
        btns.addWidget(self.btn_pause)
        btns.addWidget(self.btn_cancel)
        btns.addStretch(1)
        btns.addWidget(button("Пересканировать (F5)", "Найти новые, изменённые и удалённые файлы; принятые решения сохраняются", self.mw.rescan))
        btns.addWidget(self.btn_next)
        gl.addLayout(btns, 4, 0, 1, 4)
        self.lbl_big = QLabel("")
        self.lbl_big.setWordWrap(True)
        self.lbl_big.setStyleSheet("color:#8a6400")
        self.btn_skip_media = button("Исключить видео и аудио", "Пропускать медиафайлы при сканировании (настройка проекта)", self.skip_media)
        self.btn_skip_media.hide()
        bh = QHBoxLayout()
        bh.addWidget(self.lbl_big, 1)
        bh.addWidget(self.btn_skip_media)
        gl.addLayout(bh, 5, 0, 1, 4)
        root.addWidget(g)

        self.tabs = QTabWidget()
        files_w = QWidget()
        fl = QVBoxLayout(files_w)
        fr = QHBoxLayout()
        self.ed_filter = QLineEdit()
        self.ed_filter.setPlaceholderText(tr("Фильтр по имени или папке…"))
        self.ed_filter.textChanged.connect(self.fill_files)
        self.cmb_filter = QComboBox()
        for t, k in ((tr("Все файлы"), "all"), (tr("Только с предупреждениями"), "warn"), (tr("Сканы и фото"), "scan"), (tr("Ошибки"), "err")):
            self.cmb_filter.addItem(t, k)
        self.cmb_filter.currentIndexChanged.connect(self.fill_files)
        fr.addWidget(self.ed_filter, 1)
        fr.addWidget(self.cmb_filter)
        fl.addLayout(fr)
        self.tbl = QTableWidget(0, 7)
        self.tbl.setHorizontalHeaderLabels([tr("Файл"), tr("Папка"), tr("Тип"), tr("Стр."), tr("Размер"), tr("Распознано как"), tr("Замечания")])
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.tbl.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.tbl.setColumnWidth(0, 300)
        self.tbl.setColumnWidth(1, 200)
        self.tbl.setColumnWidth(5, 260)
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setSortingEnabled(True)
        self.tbl.doubleClicked.connect(self.open_selected)
        fl.addWidget(self.tbl, 1)
        self.tabs.addTab(files_w, tr("Файлы"))
        self.tbl_skip = QTableWidget(0, 2)
        self.tbl_skip.setHorizontalHeaderLabels([tr("Пропущено"), tr("Причина")])
        self.tbl_skip.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl_skip.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tabs.addTab(self.tbl_skip, tr("Пропущено"))
        root.addWidget(self.tabs, 1)
        self.set_running(False)

    def set_running(self, running: bool) -> None:
        self.btn_pause.setEnabled(running)
        self.btn_cancel.setEnabled(running)

    def start(self) -> None:
        self.t0 = time.time()
        self.bar.setRange(0, 0)
        self.lbl_main.setText(tr("Основной документ: анализ…"))
        self.lbl_counts.setText(tr("Поиск файлов…"))
        self.lbl_eta.setText("")
        self.btn_pause.setText(tr("Пауза"))
        self.set_running(True)

    def on_stats(self, st: dict, msg: str) -> None:
        total, done = st.get("total", 0), st.get("done", 0)
        if total:
            self.bar.setRange(0, total)
            self.bar.setValue(done)
        self.lbl_counts.setText(tr("Найдено: {0} · прочитано: {1} · распознано (OCR): {2} · из кэша: {3} · ошибки: {4}").format(
            total, done, st.get("ocr", 0), st.get("cached", 0), st.get("errors", 0)))
        if done and total and done < total:
            el = time.time() - (st.get("start") or self.t0)
            left = el / max(1, done) * (total - done)
            self.lbl_eta.setText(tr("Осталось ≈ ") + (f"{int(left // 60)} мин {int(left % 60)} с" if left >= 60 else f"{int(left)} с"))
        elif total and done >= total:
            self.lbl_eta.setText("")
        self.lbl_cur.setText(msg)

    def on_big(self, text: str) -> None:
        self.lbl_big.setText("⚠ " + text)
        self.btn_skip_media.show()

    def skip_media(self) -> None:
        self.mw.project["settings"]["skip_media"] = True
        self.mw.mark_dirty()
        self.cancel()
        self.btn_skip_media.hide()
        self.lbl_big.setText(tr("Видео и аудио будут пропускаться. Нажмите «Пересканировать (F5)»."))

    def on_main_done(self, an) -> None:
        regs = len(an.registry)
        items = len(an.items)
        self.lbl_main.setText(tr("Основной документ: найдено документов — {0}, пунктов перечня — {1}{2}").format(
            regs, items, "" if an.list_found else tr(" (раздел «Приложения» не найден)")))

    def on_failed(self, msg: str) -> None:
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.lbl_cur.setText(msg)
        self.set_running(False)

    def on_all_done(self) -> None:
        self.bar.setRange(0, 1)
        self.bar.setValue(1)
        self.set_running(False)
        el = time.time() - self.t0 if self.t0 else 0
        self.lbl_cur.setText(tr("Готово") + (f" за {int(el // 60)} мин {int(el % 60)} с" if el else ""))
        self.refresh()

    def toggle_pause(self) -> None:
        w = getattr(self.mw, "index_worker", None)
        if not w:
            return
        if w.pause_event.is_set():
            w.pause_event.clear()
            self.btn_pause.setText(tr("Пауза"))
        else:
            w.pause_event.set()
            self.btn_pause.setText(tr("Продолжить"))

    def cancel(self) -> None:
        w = getattr(self.mw, "index_worker", None)
        if w:
            w.cancel_event.set()
            w.pause_event.clear()
        self.mw.analysis_running = False

    def refresh(self) -> None:
        self.fill_files()
        sk = self.mw.project.get("skipped", [])
        self.tbl_skip.setRowCount(len(sk))
        for i, s in enumerate(sk):
            self.tbl_skip.setItem(i, 0, QTableWidgetItem(s["path"]))
            self.tbl_skip.setItem(i, 1, QTableWidgetItem(s["reason"]))
        self.tabs.setTabText(1, tr("Пропущено") + f" ({len(sk)})")

    def fill_files(self) -> None:
        from ..main_window import best_name
        from ... import doctypes
        from ...dates import iso_to_ru
        files = self.mw.project.get("files", {})
        flt = self.ed_filter.text().lower().strip()
        mode = self.cmb_filter.currentData()
        rows = []
        for h, r in files.items():
            name = best_name(r)
            folder = os.path.dirname((r.get("rels") or [""])[0])
            if flt and flt not in name.lower() and flt not in folder.lower():
                continue
            ws = [w for w in r.get("warnings", []) if w.get("code") != "signed"]
            if mode == "warn" and not ws:
                continue
            if mode == "scan" and not r.get("scan"):
                continue
            if mode == "err" and r.get("status") == "ok" and not any(w["level"] == "red" for w in ws):
                continue
            req = r.get("req") or {}
            recog = []
            if req.get("type_id"):
                recog.append(doctypes.by_id(req["type_id"]).name)
            if req.get("numbers"):
                recog.append("№ " + req["numbers"][0])
            if req.get("date"):
                recog.append("от " + iso_to_ru(req["date"]))
            notes = "; ".join(w["text"] for w in ws)
            if len(r.get("paths", [])) > 1:
                notes = (tr("одинаковые файлы ({0} шт.), в пакет пойдёт один: ").format(len(r["paths"])) +
                         ", ".join(r.get("rels") or [os.path.basename(p) for p in r["paths"]]) + "; " + notes).strip("; ")
            if r.get("signed"):
                notes = ("ЭЦП; " + notes).strip("; ")
            if r.get("never") and not r.get("main_copy"):
                notes = (tr("«никогда не прикладывать»; ") + notes).strip("; ")
            lvl = "red" if any(w["level"] == "red" for w in ws) else "yellow" if any(w["level"] == "yellow" for w in ws) else ""
            rows.append((name, folder, KIND_NAMES.get(r.get("kind", ""), r.get("kind", "")), r.get("page_count", 0), r.get("size", 0),
                         " ".join(recog), notes, lvl, h))
        self.tbl.setSortingEnabled(False)
        self.tbl.setRowCount(len(rows))
        for i, (name, folder, kind, pages, size, recog, notes, lvl, h) in enumerate(rows):
            vals = [name, folder, kind, str(pages or ""), human_size(size), recog, notes]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 0:
                    it.setData(Qt.UserRole, h)
                if j == 6 and lvl:
                    it.setForeground(QColor("#b3261e" if lvl == "red" else "#8a6400"))
                    it.setToolTip(v)
                self.tbl.setItem(i, j, it)
        self.tbl.setSortingEnabled(True)
        self.mw.pages[0]  # noqa: B018

    def open_selected(self) -> None:
        r = self.tbl.currentRow()
        if r < 0:
            return
        h = self.tbl.item(r, 0).data(Qt.UserRole)
        self.mw.pages[3].show_file_in_preview(h)
        self.mw.go_step(3)
