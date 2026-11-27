"""Шаг 1. Источники: основной документ, папки материалов, выходная папка, вид документа, режим перечня, стороны."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QFileDialog, QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QRadioButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...parties import parties_from_header
from ...paths import is_inside, long_name
from ..common import big, button, hint, tr, warn

DOC_KINDS = ["иск", "отзыв", "возражение", "апелляционная жалоба", "кассационная жалоба", "заявление", "ходатайство",
             "заявление об обеспечении", "служебная записка"]


class DropFrame(QFrame):
    def __init__(self, on_paths, text: str):
        super().__init__()
        self.setObjectName("drop")
        self.setAcceptDrops(True)
        self.on_paths = on_paths
        lay = QVBoxLayout(self)
        self.label = QLabel(text)
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setWordWrap(True)
        lay.addWidget(self.label)

    def dragEnterEvent(self, e):  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):  # noqa: N802
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()]
        if paths:
            self.on_paths(paths)


class SourcesPage(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.setAcceptDrops(True)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.addWidget(big(tr("Источники")))
        root.addWidget(hint(tr("Укажите основной документ, папки с материалами дела (в любом порядке и с любыми именами файлов) "
                               "и выходную папку. Папки и файлы можно перетаскивать прямо в окно.")))
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        root.addLayout(grid, 1)

        # основной документ
        g1 = QGroupBox(tr("Основной документ"))
        l1 = QVBoxLayout(g1)
        self.drop_main = DropFrame(self._dropped_main, "📄  " + tr("Перетащите сюда иск, отзыв, жалобу или заявление\n(DOCX, DOC, RTF, ODT, PDF, TXT)"))
        self.drop_main.setMinimumHeight(70)
        self.drop_main.setMaximumHeight(100)
        l1.addWidget(self.drop_main)
        r = QHBoxLayout()
        self.lbl_main = QLabel(tr("не выбран"))
        self.lbl_main.setWordWrap(True)
        self.lbl_main.setStyleSheet("font-weight:700")
        r.addWidget(self.lbl_main, 1)
        r.addWidget(button("Выбрать…", "Выбрать основной документ", self.pick_main))
        l1.addLayout(r)
        r2 = QHBoxLayout()
        r2.addWidget(QLabel(tr("Вид документа:")))
        self.cmb_kind = QComboBox()
        self.cmb_kind.addItems(DOC_KINDS)
        self.cmb_kind.setEditable(True)
        self.cmb_kind.currentTextChanged.connect(self._kind_changed)
        r2.addWidget(self.cmb_kind, 1)
        l1.addLayout(r2)
        mode_box = QHBoxLayout()
        self.rb_existing = QRadioButton(tr("Перечень уже есть в документе"))
        self.rb_existing.setToolTip(tr("Документ подписан и не меняется: пакет собирается строго по его перечню, номера и порядок не меняются"))
        self.rb_compose = QRadioButton(tr("Составить перечень"))
        self.rb_compose.setToolTip(tr("Документ ещё в работе: перечень составляется из подтверждённых документов реестра"))
        grp = QButtonGroup(self)
        grp.addButton(self.rb_existing)
        grp.addButton(self.rb_compose)
        self.rb_existing.toggled.connect(self._mode_changed)
        mode_box.addWidget(self.rb_existing)
        mode_box.addWidget(self.rb_compose)
        mode_box.addStretch(1)
        l1.addLayout(mode_box)
        grid.addWidget(g1, 0, 0)

        # папки материалов
        g2 = QGroupBox(tr("Материалы дела"))
        l2 = QVBoxLayout(g2)
        self.drop_src = DropFrame(self._dropped_sources, "📁  " + tr("Перетащите сюда папки и отдельные файлы\n(можно несколько: «Переписка» на сетевом диске, «Сканы» на флешке…)"))
        self.drop_src.setMinimumHeight(60)
        self.drop_src.setMaximumHeight(90)
        l2.addWidget(self.drop_src)
        self.lst_src = QListWidget()
        self.lst_src.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.lst_src.setMinimumHeight(90)
        l2.addWidget(self.lst_src, 1)
        r3 = QHBoxLayout()
        r3.addWidget(button("Добавить папку…", "Добавить папку с материалами (с вложенными папками)", self.add_folder))
        r3.addWidget(button("Добавить файлы…", "Добавить отдельные файлы", self.add_files))
        r3.addWidget(button("Убрать", "Убрать выбранные источники из проекта (файлы не удаляются)", self.remove_sources))
        r3.addStretch(1)
        l2.addLayout(r3)
        grid.addWidget(g2, 0, 1)

        # выходная папка и параметры
        g3 = QGroupBox(tr("Результат"))
        l3 = QGridLayout(g3)
        l3.addWidget(QLabel(tr("Выходная папка:")), 0, 0)
        self.lbl_out = QLabel(tr("не выбрана"))
        self.lbl_out.setWordWrap(True)
        self.lbl_out.setStyleSheet("font-weight:700")
        l3.addWidget(self.lbl_out, 0, 1)
        l3.addWidget(button("Выбрать…", "Папка, где будут созданы пакет, архив, проект и служебные данные", self.pick_output), 0, 2)
        l3.addWidget(QLabel(tr("Название проекта:")), 1, 0)
        self.ed_name = QLineEdit()
        self.ed_name.editingFinished.connect(self._name_changed)
        l3.addWidget(self.ed_name, 1, 1, 1, 2)
        l3.addWidget(QLabel(tr("Распознавание:")), 2, 0)
        self.cmb_ocr = QComboBox()
        self.cmb_ocr.addItem(tr("Быстро — первые и последняя страницы длинных сканов"), "fast")
        self.cmb_ocr.addItem(tr("Полностью — все страницы"), "full")
        self.cmb_ocr.currentIndexChanged.connect(self._ocr_changed)
        l3.addWidget(self.cmb_ocr, 2, 1, 1, 2)
        l3.addWidget(QLabel(tr("Пароли:")), 3, 0)
        self.ed_pw = QLineEdit()
        self.ed_pw.setPlaceholderText(tr("пароли к защищённым PDF и архивам, через запятую (в проект не сохраняются)"))
        self.ed_pw.setEchoMode(QLineEdit.PasswordEchoOnEdit)
        self.ed_pw.editingFinished.connect(self._pw_changed)
        l3.addWidget(self.ed_pw, 3, 1, 1, 2)
        from PySide6.QtWidgets import QCheckBox
        self.chk_sig = QCheckBox(tr("Проверять подпись или визу на каждом листе сканов"))
        self.chk_sig.toggled.connect(self._sig_changed)
        l3.addWidget(self.chk_sig, 4, 0, 1, 3)
        l3.setColumnStretch(1, 1)
        l3.setRowStretch(5, 1)
        l3.setVerticalSpacing(10)
        grid.addWidget(g3, 1, 0)

        # стороны
        g4 = QGroupBox(tr("Стороны (подтягиваются из шапки документа)"))
        l4 = QVBoxLayout(g4)
        self.tbl_parties = QTableWidget(0, 4)
        self.tbl_parties.setHorizontalHeaderLabels([tr("Роль"), tr("Наименование"), tr("Синонимы (через ;)"), tr("БИН/ИИН")])
        self.tbl_parties.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl_parties.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tbl_parties.itemChanged.connect(self._parties_edited)
        l4.addWidget(self.tbl_parties, 1)
        r4 = QHBoxLayout()
        r4.addWidget(button("Из шапки документа", "Заново распознать стороны в шапке основного документа", self.parties_from_doc))
        r4.addWidget(button("Добавить сторону", "", self.add_party))
        r4.addWidget(button("Удалить", "", self.del_party))
        r4.addStretch(1)
        l4.addLayout(r4)
        grid.addWidget(g4, 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        bottom = QHBoxLayout()
        self.btn_reset = button("✕  Начать заново", "Очистить окно: убрать документ, папки, стороны и результаты (текущий проект можно сохранить)", self.mw.new_project)
        self.btn_reset.setObjectName("reset")
        bottom.addWidget(self.btn_reset)
        self.lbl_check = QLabel("")
        self.lbl_check.setStyleSheet("color:#a1150c; font-weight:700")
        bottom.addWidget(self.lbl_check, 1)
        self.btn_start = button("Начать анализ  ▶", "Прочитать основной документ и все файлы папок (в фоне)", self.mw.start_analysis)
        self.btn_start.setObjectName("go")
        bottom.addWidget(self.btn_start)
        root.addLayout(bottom)
        self._loading = False

    # ------------------------------------------------------------------ отображение
    def refresh(self) -> None:
        self._loading = True
        p = self.mw.project
        md = (p.get("main_doc") or {}).get("path")
        self.lbl_main.setText(md or tr("не выбран"))
        self.cmb_kind.setCurrentText(p.get("doc_kind", "иск"))
        mode = p["settings"].get("list_mode", "existing")
        self.rb_existing.setChecked(mode == "existing")
        self.rb_compose.setChecked(mode == "compose")
        self.lst_src.clear()
        for s in p.get("sources", []):
            it = QListWidgetItem(("📁 " if os.path.isdir(s) else "⚠ ") + s)
            it.setData(Qt.UserRole, ("src", s))
            if not os.path.exists(s):
                it.setToolTip(tr("Папка недоступна (отключён диск или сеть?)"))
            self.lst_src.addItem(it)
        for f in p.get("extra_files", []):
            it = QListWidgetItem("📄 " + f)
            it.setData(Qt.UserRole, ("file", f))
            self.lst_src.addItem(it)
        self.lbl_out.setText(p.get("output_dir") or tr("не выбрана"))
        self.ed_name.setText(p.get("name", ""))
        self.cmb_ocr.setCurrentIndex(0 if p["settings"].get("ocr_mode", "fast") == "fast" else 1)
        self.ed_pw.setText(", ".join(p.get("passwords", [])))
        self.chk_sig.setChecked(bool(p["settings"].get("signature_check")))
        self._fill_parties()
        self.lbl_check.setText(tr(self.mw.validate_sources()) if (md or p.get("sources")) else "")
        self._loading = False

    def _fill_parties(self):
        self._loading = True
        parties = self.mw.project.get("parties") or []
        self.tbl_parties.setRowCount(len(parties))
        for i, pt in enumerate(parties):
            for j, val in enumerate([pt.get("role", ""), pt.get("name", ""), "; ".join(pt.get("synonyms", [])), pt.get("bin", "")]):
                self.tbl_parties.setItem(i, j, QTableWidgetItem(val))
        self._loading = False

    # ------------------------------------------------------------------ действия
    def dragEnterEvent(self, e):  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):  # noqa: N802
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()]
        files = [p for p in paths if os.path.isfile(p)]
        if not (self.mw.project.get("main_doc") or {}).get("path") and len(files) == 1 and not any(os.path.isdir(p) for p in paths):
            self._dropped_main(files)
        else:
            self._dropped_sources(paths)

    def _dropped_main(self, paths):
        p = paths[0]
        if os.path.isdir(p):
            warn(self, "Основной документ", "Перетащите файл документа, а не папку.")
            return
        self.set_main(p)

    def set_main(self, p: str) -> None:
        p = long_name(os.path.abspath(p))
        self.mw.push_undo()
        self.mw.project["main_doc"] = {"path": os.path.abspath(p)}
        if not self.mw.project.get("name") or self.mw.project["name"] == "Новый проект":
            self.mw.project["name"] = Path(p).stem[:60]
        low = Path(p).stem.lower()
        for k in DOC_KINDS:
            if k.split()[0][:5] in low:
                self.mw.project["doc_kind"] = k
                break
        self.mw.mark_dirty()
        self.parties_from_doc(silent=True)
        self.refresh()

    def pick_main(self):
        p, _ = QFileDialog.getOpenFileName(self, tr("Основной документ"), "", tr("Документы") + " (*.docx *.docm *.doc *.rtf *.odt *.pdf *.txt);;" + tr("Все файлы") + " (*.*)")
        if p:
            self.set_main(p)

    def _dropped_sources(self, paths):
        self.mw.push_undo()
        p = self.mw.project
        for x in paths:
            x = long_name(os.path.abspath(x))
            if os.path.isdir(x):
                if x not in p["sources"]:
                    p["sources"].append(x)
            elif os.path.isfile(x):
                if x not in p["extra_files"]:
                    p["extra_files"].append(x)
        self.mw.mark_dirty()
        self.refresh()

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, tr("Папка с материалами дела"))
        if d:
            self._dropped_sources([d])

    def add_files(self):
        fs, _ = QFileDialog.getOpenFileNames(self, tr("Файлы материалов"))
        if fs:
            self._dropped_sources(fs)

    def remove_sources(self):
        sel = [it.data(Qt.UserRole) for it in self.lst_src.selectedItems()]
        if not sel:
            return
        self.mw.push_undo()
        p = self.mw.project
        p["sources"] = [s for s in p["sources"] if ("src", s) not in sel]
        p["extra_files"] = [s for s in p["extra_files"] if ("file", s) not in sel]
        self.mw.mark_dirty()
        self.refresh()

    def pick_output(self):
        d = QFileDialog.getExistingDirectory(self, tr("Выходная папка"))
        if not d:
            return
        d = long_name(os.path.abspath(d))
        if len(d) > 110:
            from ..common import ask
            r = ask(self, "Слишком длинный путь",
                    tr("Путь к выходной папке очень длинный ({0} символов).\n\nВнутри неё будут папки и файлы пакета, а Windows, проводник и "
                       "Судебный кабинет плохо работают с путями длиннее 260 символов — имена файлов придётся сильно сокращать.\n\n"
                       "Лучше выбрать короткую папку, например C:\\Приложения или папку на рабочем столе.").format(len(d)),
                    ("Выбрать другую папку", "Всё равно использовать эту"))
            if r == 0:
                return self.pick_output()
        for s in self.mw.project.get("sources", []):
            if is_inside(Path(d), Path(s)) or os.path.abspath(d) == os.path.abspath(s):
                warn(self, "Выходная папка", "Выходная папка не может совпадать с папкой материалов или находиться внутри неё — иначе пакет попадёт в следующее сканирование.")
                return
        self.mw.push_undo()
        self.mw.project["output_dir"] = os.path.abspath(d)
        from ... import project as P
        old_path = self.mw.project.get("_path")
        if not old_path or not self.mw.project.get("_path_custom"):
            # проект и его служебные файлы — в новой выходной папке
            self.mw.project["_path"] = str(P.default_project_path(self.mw.project))
        if not old_path or self.mw.project["_path"] != old_path:
            if os.path.exists(self.mw.project["_path"]):
                from ..common import ask
                if ask(self, "Проект уже есть", "В этой папке уже есть проект с таким названием. Открыть его?") == 0:
                    self.mw.open_project(Path(self.mw.project["_path"]))
                    return
        self.mw.cache = None
        self.mw.mark_dirty()
        self.refresh()

    def _kind_changed(self, t):
        if self._loading:
            return
        self.mw.project["doc_kind"] = t
        self.mw.mark_dirty()

    def _mode_changed(self):
        if self._loading:
            return
        self.mw.push_undo()
        self.mw.project["settings"]["list_mode"] = "existing" if self.rb_existing.isChecked() else "compose"
        self.mw.mark_dirty()

    def _name_changed(self):
        if self._loading:
            return
        name = self.ed_name.text().strip()
        if name and name != self.mw.project.get("name"):
            self.mw.project["name"] = name
            self.mw.mark_dirty()

    def _ocr_changed(self):
        if self._loading:
            return
        self.mw.project["settings"]["ocr_mode"] = self.cmb_ocr.currentData()
        self.mw.mark_dirty()

    def _sig_changed(self, v):
        if self._loading:
            return
        self.mw.project["settings"]["signature_check"] = bool(v)
        self.mw.mark_dirty()

    def _pw_changed(self):
        self.mw.project["passwords"] = [x.strip() for x in self.ed_pw.text().split(",") if x.strip()]

    def _parties_edited(self, _item):
        if self._loading:
            return
        rows = []
        for i in range(self.tbl_parties.rowCount()):
            vals = [(self.tbl_parties.item(i, j).text() if self.tbl_parties.item(i, j) else "") for j in range(4)]
            if not any(vals):
                continue
            rows.append({"role": vals[0].strip(), "name": vals[1].strip(),
                         "synonyms": [s.strip() for s in vals[2].split(";") if s.strip()], "bin": vals[3].strip()})
        self.mw.push_undo()
        self.mw.project["parties"] = rows
        self.mw.mark_dirty()

    def parties_from_doc(self, silent: bool = False):
        md = (self.mw.project.get("main_doc") or {}).get("path")
        if not md:
            return
        try:
            from ...docreader import read_main_document
            doc = read_main_document(md)
            found = parties_from_header([p.full for p in doc.paras])
        except Exception as e:  # noqa: BLE001
            if not silent:
                warn(self, "Стороны", f"Не удалось прочитать документ: {e}")
            return
        if found:
            self.mw.project["parties"] = found
            self.mw.mark_dirty()
            self._fill_parties()
        elif not silent:
            warn(self, "Стороны", "В шапке документа стороны не найдены — заполните таблицу вручную.")

    def add_party(self):
        self.mw.project.setdefault("parties", []).append({"role": "Третье лицо", "name": "", "synonyms": [], "bin": ""})
        self._fill_parties()

    def del_party(self):
        r = self.tbl_parties.currentRow()
        if r >= 0:
            self.mw.push_undo()
            del self.mw.project["parties"][r]
            self.mw.mark_dirty()
            self._fill_parties()
