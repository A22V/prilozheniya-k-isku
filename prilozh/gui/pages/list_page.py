"""Шаг 5. Перечень и настройки пакета: редактор перечня, шаблон имён с предпросмотром, преобразования, сжатие,
профиль лимитов; справа — дерево будущего пакета и итоговый размер."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QScrollArea, QSplitter, QTableWidget,
                               QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ... import config, listing
from ... import project as P
from ..common import big, button, friendly_error, hint, human_size, info, open_path, status_colors, status_icon, tr, warn

ORDERS = [("по первому упоминанию в тексте", "mention"), ("хронологически", "chrono"), ("по группам", "groups"), ("вручную", "manual")]


class ListPage(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self._loading = False
        self.plan = None
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.addWidget(big(tr("Перечень приложений и настройки пакета")))
        self.lbl_mode = hint("")
        root.addWidget(self.lbl_mode)
        split = QSplitter(Qt.Horizontal)

        # ---------- перечень
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        tb0 = QHBoxLayout()
        self.cmb_order = QComboBox()
        for t, k in ORDERS:
            self.cmb_order.addItem(tr(t), k)
        tb0.addWidget(QLabel(tr("Порядок:")))
        tb0.addWidget(self.cmb_order)
        self.btn_compose = button("Составить заново", "Составить перечень из подтверждённых документов реестра в выбранном порядке", self.compose)
        tb0.addWidget(self.btn_compose)
        tb0.addStretch(1)
        ll.addLayout(tb0)
        tb = QHBoxLayout()
        self.btn_up = button("▲", "Переместить пункт выше", lambda: self.move(-1))
        self.btn_down = button("▼", "Переместить пункт ниже", lambda: self.move(1))
        self.btn_add = button("+", "Добавить пункт", self.add_item)
        self.btn_del = button("−", "Удалить пункт", self.del_item)
        self.btn_split = button("Разбить серию", "Разделить пункт с несколькими документами на отдельные пункты", self.split_item)
        self.btn_merge = button("Объединить", "Объединить выбранные пункты в один", self.merge_items)
        for b in (self.btn_up, self.btn_down, self.btn_add, self.btn_del, self.btn_split, self.btn_merge):
            tb.addWidget(b)
        tb.addStretch(1)
        ll.addLayout(tb)
        self.tbl = QTableWidget(0, 5)
        self.tbl.setHorizontalHeaderLabels([tr("№"), tr("Формулировка пункта"), tr("Короткое название (папка)"), tr("Док."), tr("Файлы")])
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl.setColumnWidth(0, 40)
        self.tbl.setColumnWidth(2, 230)
        self.tbl.setColumnWidth(3, 45)
        self.tbl.setColumnWidth(4, 50)
        self.tbl.setWordWrap(True)
        self.tbl.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl.itemChanged.connect(self.on_edit)
        ll.addWidget(self.tbl, 1)
        ob = QHBoxLayout()
        ob.addWidget(button("Копировать текст", "Готовый текст раздела для вставки в Word или в поле Судебного кабинета", self.copy_text))
        ob.addWidget(button("Экспорт в DOCX…", "Отдельный документ с перечнем (Times New Roman)", self.export_docx))
        ob.addWidget(button("Вставить в копию документа…", "Заменить раздел «Приложения» в КОПИИ основного документа; исходный файл не меняется", self.insert_copy))
        ob.addStretch(1)
        ll.addLayout(ob)
        self.lst_warn = QListWidget()
        self.lst_warn.setMaximumHeight(120)
        ll.addWidget(self.lst_warn)
        split.addWidget(left)

        # ---------- настройки
        sett = QWidget()
        sl = QVBoxLayout(sett)
        sl.setContentsMargins(0, 0, 0, 0)
        g1 = QGroupBox(tr("Имена и структура"))
        f1 = QFormLayout(g1)
        self.ed_tpl = QLineEdit()
        self.ed_tpl.setToolTip(tr("Поля: {Пункт} {Порядковый} {Вид} {Номер} {Дата} {Короткое}. Пустые реквизиты пропускаются вместе с «№»/«от»."))
        self.ed_tpl.editingFinished.connect(lambda: self.set_opt("name_template", self.ed_tpl.text().strip()))
        f1.addRow(tr("Шаблон имени файла:"), self.ed_tpl)
        self.lbl_tpl_prev = QLabel("")
        self.lbl_tpl_prev.setObjectName("hint")
        self.lbl_tpl_prev.setWordWrap(True)
        f1.addRow("", self.lbl_tpl_prev)
        self.ed_pkg = QLineEdit()
        self.ed_pkg.editingFinished.connect(lambda: self.set_opt("package_template", self.ed_pkg.text().strip()))
        f1.addRow(tr("Имя пакета:"), self.ed_pkg)
        self.chk = {}
        for key, text, tip in (
            ("subfolders", "Подпапки по пунктам", "Без подпапок все файлы лежат в одной папке с префиксом «01_…»"),
            ("one_pdf_per_item", "Один PDF на пункт (с закладками)", ""),
            ("one_pdf_volume", "Сводный том PDF с оглавлением", ""),
            ("spaces_to_underscore", "Пробелы → «_»", ""),
            ("translit", "Транслитерация имён в латиницу", "Если портал или получатель не принимает кириллицу"),
        ):
            c = QCheckBox(tr(text))
            if tip:
                c.setToolTip(tr(tip))
            c.toggled.connect(lambda v, k=key: self.set_opt(k, v))
            self.chk[key] = c
            f1.addRow(c)
        sl.addWidget(g1)
        g2 = QGroupBox(tr("Преобразования копий"))
        f2 = QFormLayout(g2)
        for key, text, tip in (
            ("images_to_pdf", "Изображения → PDF A4 (поворот по EXIF)", ""),
            ("photos_as_is", "Фотоматериалы оставить как есть (JPG)", ""),
            ("autocontrast", "Автоконтраст фото листов", ""),
            ("crop_sheet", "Кадрировать фото по краям листа (выравнивание перспективы)", ""),
            ("office_to_pdf", "Word → PDF (через MS Office / LibreOffice)", "Если ни того ни другого нет — файл идёт как есть с предупреждением"),
            ("excel_to_pdf", "Excel → PDF", ""),
            ("ocr_layer", "Невидимый текстовый слой в сканах (поисковый PDF)", ""),
            ("clean_metadata", "Очистить метаданные (автор и пр.) в копиях", ""),
            ("stamp", "Штамп «Приложение № N к иску» на первом листе", "На файлы с ЭЦП штампы не ставятся"),
            ("page_numbers", "Сквозная нумерация листов", ""),
        ):
            c = QCheckBox(tr(text))
            if tip:
                c.setToolTip(tr(tip))
            c.toggled.connect(lambda v, k=key: self.set_opt(k, v))
            self.chk[key] = c
            f2.addRow(c)
        self.cmb_cmp = QComboBox()
        for t, k in ((tr("не сжимать"), "none"), (tr("без потерь (структура)"), "lossless"), (tr("стандарт (150 dpi, JPEG 75)"), "standard"),
                     (tr("сильное (ч/б 200 dpi для текстовых сканов)"), "strong")):
            self.cmb_cmp.addItem(t, k)
        self.cmb_cmp.currentIndexChanged.connect(lambda: self.set_opt("compress", self.cmb_cmp.currentData()))
        f2.addRow(tr("Сжатие PDF:"), self.cmb_cmp)
        hint_cmp = hint(tr("После сжатия читаемость проверяется распознаванием контрольной страницы; при ухудшении > 10% — откат на уровень ниже. Файлы с ЭЦП не сжимаются."))
        f2.addRow(hint_cmp)
        sl.addWidget(g2)
        g3 = QGroupBox(tr("Лимиты и архив"))
        f3 = QFormLayout(g3)
        self.cmb_lim = QComboBox()
        self.cmb_lim.currentIndexChanged.connect(lambda: self.set_opt("limits_profile", self.cmb_lim.currentText()))
        f3.addRow(tr("Профиль лимитов:"), self.cmb_lim)
        self.lbl_lim = QLabel("")
        self.lbl_lim.setObjectName("hint")
        self.lbl_lim.setWordWrap(True)
        f3.addRow(self.lbl_lim)
        self.chk_report = QCheckBox(tr("Включить отчёт проверки в архив"))
        self.chk_report.toggled.connect(lambda v: self.set_opt("include_report_in_zip", v))
        f3.addRow(self.chk_report)
        self.ed_aes = QLineEdit()
        self.ed_aes.setEchoMode(QLineEdit.Password)
        self.ed_aes.setPlaceholderText(tr("без пароля"))
        self.ed_aes.setToolTip(tr("Шифрование AES-256 — для передачи коллегам. Суд такой архив не откроет!"))
        self.ed_aes.editingFinished.connect(lambda: self.set_opt("aes_password", self.ed_aes.text()))
        f3.addRow(tr("Пароль архива (AES-256):"), self.ed_aes)
        sl.addWidget(g3)
        sl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(sett)
        from PySide6.QtWidgets import QTabWidget
        self.right_tabs = QTabWidget()
        self.right_tabs.addTab(scroll, tr("Настройки пакета"))

        # ---------- дерево пакета
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rh = QHBoxLayout()
        rh.addWidget(QLabel("<b>" + tr("Будущий пакет") + "</b>"))
        rh.addStretch(1)
        rh.addWidget(button("Обновить", "Пересчитать план пакета", self.update_plan))
        rl.addLayout(rh)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([tr("Папка / файл"), tr("Размер"), tr("Преобразования")])
        self.tree.setColumnWidth(0, 330)
        self.tree.setColumnWidth(1, 70)
        rl.addWidget(self.tree, 1)
        self.lbl_total = QLabel("")
        self.lbl_total.setWordWrap(True)
        rl.addWidget(self.lbl_total)
        self.right_tabs.addTab(right, tr("Будущий пакет"))
        rw = QWidget()
        rwl = QVBoxLayout(rw)
        rwl.setContentsMargins(0, 0, 0, 0)
        rwl.addWidget(self.right_tabs, 1)
        rwl.addWidget(button("К проверке и сборке  ▶", "", lambda: self.mw.go_step(5), primary=True))
        split.addWidget(rw)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([800, 560])
        self.cmb_order.setMinimumWidth(220)
        root.addWidget(split, 1)
        self.plan_timer = QTimer(self)
        self.plan_timer.setSingleShot(True)
        self.plan_timer.timeout.connect(self.update_plan)

    # ------------------------------------------------------------------ отображение
    def on_show(self):
        self.refresh()

    def refresh(self) -> None:
        self._loading = True
        pr = self.mw.project
        st = pr["settings"]
        listing.ensure_short_names(pr)
        existing = st.get("list_mode", "existing") == "existing" and pr.get("analysis", {}).get("list_found", False)
        self.lbl_mode.setText(tr("Режим «Перечень уже есть»: перечень взят из документа дословно, номера и порядок не меняются — пакет собирается строго по нему. "
                                 "Можно менять только короткие названия папок.") if existing else
                              tr("Режим «Составить перечень»: пункты строятся из подтверждённых документов реестра; формулировки и порядок можно править, ручная правка не перезаписывается."))
        for w in (self.btn_compose, self.cmb_order, self.btn_up, self.btn_down, self.btn_add, self.btn_del, self.btn_split, self.btn_merge):
            w.setEnabled(not existing)
        i = self.cmb_order.findData(st.get("order", "mention"))
        self.cmb_order.setCurrentIndex(max(0, i))
        items = pr.get("items", [])
        by_id = {d["id"]: d for d in pr.get("registry", [])}
        self.tbl.setRowCount(len(items))
        for r, it in enumerate(items):
            docs = [by_id[x] for x in it.get("doc_ids", []) if x in by_id]
            nfiles = sum(len(d.get("files", [])) for d in docs)
            vals = [str(it["number"]), it["text"], it.get("short", ""), str(len(docs)), str(nfiles)]
            for c, v in enumerate(vals):
                cell = QTableWidgetItem(v)
                if c in (0, 3, 4) or (c == 1 and existing):
                    cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                if c == 4 and nfiles == 0:
                    cell.setForeground(QColor("#b3261e"))
                if c == 1 and it.get("text_manual"):
                    cell.setToolTip(tr("Формулировка изменена вручную — при пересчёте не перезаписывается"))
                self.tbl.setItem(r, c, cell)
        self.tbl.resizeRowsToContents()
        self.ed_tpl.setText(st.get("name_template", ""))
        self.ed_pkg.setText(st.get("package_template", ""))
        for k, c in self.chk.items():
            c.setChecked(bool(st.get(k, False)))
        self.cmb_cmp.setCurrentIndex(max(0, self.cmb_cmp.findData(st.get("compress", "none"))))
        self.cmb_lim.clear()
        cfg = config.load("limits")
        for name in (cfg.get("profiles") or {}):
            self.cmb_lim.addItem(name)
        self.cmb_lim.setCurrentText(st.get("limits_profile") or cfg.get("default", ""))
        prof = (cfg.get("profiles") or {}).get(self.cmb_lim.currentText(), {})
        self.lbl_lim.setText(tr("Файл ≤ {0} МБ, архив ≤ {1} МБ").format(prof.get("max_file_mb") or "∞", prof.get("max_archive_mb") or "∞") +
                             (f". {prof.get('note')}" if prof.get("note") else "") + tr(" (значения — в settings/user_config/limits.yaml)"))
        self.chk_report.setChecked(bool(st.get("include_report_in_zip")))
        self.ed_aes.setText(st.get("aes_password", ""))
        self._loading = False
        self.fill_warnings()
        self.plan_timer.start(200)

    def fill_warnings(self) -> None:
        self.lst_warn.clear()
        pr = self.mw.project
        ws = listing.item_completeness(pr) + listing.checklist(pr)
        for w in ws:
            it = QListWidgetItem(f"{status_icon(w['level'])}  {w['text']}")
            it.setForeground(status_colors(w["level"])[0])
            self.lst_warn.addItem(it)
        if not ws:
            self.lst_warn.addItem(tr("✓ Полнота пунктов и чек-лист обязательных приложений — без замечаний"))

    def update_plan(self) -> None:
        from ...packager import plan
        try:
            self.plan = plan(self.mw.project)
        except Exception as e:  # noqa: BLE001
            self.lbl_total.setText(tr("План не построен: ") + friendly_error(e))
            return
        pl = self.plan
        self.tree.clear()
        root = QTreeWidgetItem(self.tree, ["📦 " + pl["package_name"], human_size(pl["est_size"]), ""])
        QTreeWidgetItem(root, ["00_Опись_приложений.docx / .pdf", "", ""])
        opnames = {"images_to_pdf": "фото→PDF", "office_to_pdf": "Word→PDF", "email_to_pdf": "письмо→PDF", "compress": "сжатие",
                   "extract_pages": "страницы", "ocr_layer": "текст. слой", "clean_meta": "метаданные", "heic_to_jpg": "HEIC→JPG"}
        for pi in pl["items"]:
            parent = root
            if pi["folder"]:
                parent = QTreeWidgetItem(root, ["📁 " + pi["folder"], human_size(sum(f["est_size"] for f in pi["files"])), ""])
                if not pi["files"]:
                    parent.setForeground(0, QColor("#b3261e"))
                    parent.setToolTip(0, tr("Нет файлов — папка не будет создана"))
            for f in pi["files"]:
                ops = ", ".join(opnames.get(o, o) for o in f["ops"] if o != "clean_meta")
                if f["signed"]:
                    ops = "ЭЦП — как есть"
                it = QTreeWidgetItem(parent, [f["out_name"] + f["ext"], human_size(f["est_size"]), ops])
                it.setToolTip(0, "\n".join(f["sources"]))
                if f.get("over_limit"):
                    it.setForeground(0, QColor("#b3261e"))
                for sp in f["sig_files"]:
                    QTreeWidgetItem(parent, [f["out_name"] + f["ext"] + Path(sp).suffix, "", "подпись"])
        QTreeWidgetItem(root, ["_Отчёт_проверки.pdf", "", "внутренний, в архив не входит" if not self.mw.project["settings"].get("include_report_in_zip") else ""])
        root.setExpanded(True)
        for i in range(root.childCount()):
            root.child(i).setExpanded(True)
        big_ = ", ".join(f"{n} ({human_size(s)})" for s, n in pl["largest"][:3])
        self.lbl_total.setText(tr("Итого: файлов ≈ {0}, размер ≈ {1} (до сжатия). Крупнейшие: {2}").format(pl["files_count"], human_size(pl["est_size"]), big_) +
                               ("\n" + "\n".join(w["text"] for w in pl["warnings"]) if pl["warnings"] else ""))
        vals = {"Пункт": "05", "Порядковый": "1", "Вид": "Договор_займа", "Номер": "45-12/24", "Дата": "15.03.2024", "Короткое": "Договор_займа"}
        from ...naming import render
        st = self.mw.project["settings"]
        self.lbl_tpl_prev.setText(tr("Пример: ") + render(st.get("name_template", ""), vals, st.get("spaces_to_underscore", True), st.get("translit", False)) + ".pdf · " +
                                  tr("без номера: ") + render(st.get("name_template", ""), dict(vals, Номер="", Вид="Акт_осмотра"), st.get("spaces_to_underscore", True), st.get("translit", False)) + ".pdf")

    # ------------------------------------------------------------------ правка
    def set_opt(self, key, value) -> None:
        if self._loading:
            return
        st = self.mw.project["settings"]
        if st.get(key) == value:
            return
        self.mw.push_undo()
        st[key] = value
        self.mw.mark_dirty()
        self.plan_timer.start(400)

    def on_edit(self, cell) -> None:
        if self._loading:
            return
        r, c = cell.row(), cell.column()
        items = self.mw.project.get("items", [])
        if r >= len(items):
            return
        it = items[r]
        self.mw.push_undo()
        if c == 1:
            it["text"] = cell.text().strip()
            it["text_manual"] = True
        elif c == 2:
            it["short"] = listing.sanitize_component(cell.text().strip())[:40]
            it["short_manual"] = True
        P.log_decision(self.mw.project, "Пункт перечня изменён", f"{it['number']}: {it['text'][:80]}")
        self.mw.mark_dirty()
        self.plan_timer.start(400)

    def compose(self) -> None:
        self.mw.push_undo()
        st = self.mw.project["settings"]
        st["order"] = self.cmb_order.currentData()
        self.mw.project["items"] = listing.compose_items(self.mw.project, st["order"])
        for it in self.mw.project["items"]:
            for did in it["doc_ids"]:
                d = self.mw.doc(did)
                if d:
                    d["list_items"] = [it["number"]]
        P.log_decision(self.mw.project, "Перечень составлен", f"порядок: {self.cmb_order.currentText()}")
        self.mw.mark_dirty()
        self.refresh()

    def _renumber(self) -> None:
        for i, it in enumerate(self.mw.project["items"], 1):
            it["number"] = str(i)
            for did in it.get("doc_ids", []):
                d = self.mw.doc(did)
                if d:
                    d["list_items"] = [str(i)]

    def move(self, step: int) -> None:
        r = self.tbl.currentRow()
        items = self.mw.project.get("items", [])
        if r < 0 or not (0 <= r + step < len(items)):
            return
        self.mw.push_undo()
        items[r], items[r + step] = items[r + step], items[r]
        self.mw.project["settings"]["order"] = "manual"
        self._renumber()
        self.mw.mark_dirty()
        self.refresh()
        self.tbl.selectRow(r + step)

    def add_item(self) -> None:
        self.mw.push_undo()
        items = self.mw.project.setdefault("items", [])
        items.append({"number": str(len(items) + 1), "text": tr("Новый пункт"), "doc_ids": [], "source": "manual", "text_manual": True})
        self.mw.mark_dirty()
        self.refresh()

    def del_item(self) -> None:
        r = self.tbl.currentRow()
        items = self.mw.project.get("items", [])
        if r < 0 or r >= len(items):
            return
        self.mw.push_undo()
        del items[r]
        self._renumber()
        self.mw.mark_dirty()
        self.refresh()

    def split_item(self) -> None:
        r = self.tbl.currentRow()
        items = self.mw.project.get("items", [])
        if r < 0 or len(items[r].get("doc_ids", [])) < 2:
            return
        self.mw.push_undo()
        it = items.pop(r)
        new = []
        for did in it["doc_ids"]:
            d = self.mw.doc(did)
            new.append({"number": "", "text": listing.item_text_for_docs([d]) if d else "", "doc_ids": [did], "source": "composed"})
        items[r:r] = new
        self._renumber()
        self.mw.mark_dirty()
        self.refresh()

    def merge_items(self) -> None:
        rows = sorted({i.row() for i in self.tbl.selectedItems()})
        items = self.mw.project.get("items", [])
        if len(rows) < 2:
            warn(self, "Объединение", "Выберите несколько пунктов (Ctrl+клик).")
            return
        self.mw.push_undo()
        first = items[rows[0]]
        for r in rows[1:]:
            first["doc_ids"] += items[r]["doc_ids"]
        docs = [self.mw.doc(x) for x in first["doc_ids"] if self.mw.doc(x)]
        if len({d["type_id"] for d in docs}) == 1:
            first["text"] = listing.item_text_for_docs(docs)
        else:
            first["text"] = "; ".join(d["title"] for d in docs)
        first.pop("short_manual", None)
        for r in reversed(rows[1:]):
            del items[r]
        self._renumber()
        self.mw.mark_dirty()
        self.refresh()

    # ------------------------------------------------------------------ вывод
    def copy_text(self) -> None:
        QGuiApplication.clipboard().setText(listing.list_plain_text(self.mw.project.get("items", [])))
        self.mw.status("Текст перечня скопирован в буфер обмена")

    def export_docx(self) -> None:
        start = str(Path(self.mw.project.get("output_dir") or "") / "Перечень_приложений.docx")
        p, _ = QFileDialog.getSaveFileName(self, tr("Экспорт перечня"), start, "*.docx")
        if not p:
            return
        try:
            listing.export_docx(self.mw.project.get("items", []), Path(p), "Приложение")
            open_path(p, select=True)
        except Exception as e:  # noqa: BLE001
            warn(self, "Экспорт", friendly_error(e))

    def insert_copy(self) -> None:
        md = Path((self.mw.project.get("main_doc") or {}).get("path", ""))
        if md.suffix.lower() not in (".docx", ".docm"):
            warn(self, "Вставка в копию", "Вставка возможна только в документ Word (.docx).")
            return
        start = str(Path(self.mw.project.get("output_dir") or md.parent) / (md.stem + "_с_перечнем.docx"))
        p, _ = QFileDialog.getSaveFileName(self, tr("Копия основного документа"), start, "*.docx")
        if not p:
            return
        if Path(p).resolve() == md.resolve():
            warn(self, "Вставка в копию", "Нельзя перезаписать исходный документ — выберите другое имя.")
            return
        an = self.mw.project.get("analysis", {})
        old_to_new = {}
        for d in self.mw.project.get("registry", []):
            for a in d.get("app_refs", []):
                if d.get("list_items"):
                    try:
                        old_to_new[int(a)] = int(d["list_items"][0])
                    except ValueError:
                        pass
        try:
            rep = listing.insert_into_copy(md, self.mw.project.get("items", []), Path(p), tuple(an.get("list_para_range") or (-1, -1)), old_to_new)
        except Exception as e:  # noqa: BLE001
            warn(self, "Вставка в копию", friendly_error(e))
            return
        msg = tr("Перечень вставлен в копию: ") + p
        if rep["updated_refs"]:
            msg += "\n\n" + tr("Обновлены ссылки «(приложение № N)» (подсвечены жёлтым): ") + ", ".join(f"{a}→{b}" for a, b in rep["updated_refs"])
        info(self, "Готово", msg)
        open_path(p, select=True)
