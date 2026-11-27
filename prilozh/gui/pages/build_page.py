"""Шаг 6. Проверка и сборка: сводка предупреждений по уровням (переход к месту проблемы, «Принято, не исправлять»),
сборка в фоне, результаты, версии пакета и их сравнение."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem, QProgressBar,
                               QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ... import listing, packager
from ... import project as P
from ...paths import disp
from ..common import ask, big, button, hint, info, open_path, status_colors, status_icon, tr, warn
from ..workers import FuncWorker

LEVELS = {"red": "Проблема", "yellow": "Проверить", "info": "Информация"}


class BuildPage(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.warnings: list[dict] = []
        self.result = None
        self.worker = None
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.addWidget(big(tr("Проверка и сборка")))
        root.addWidget(hint(tr("Всё красное нужно решить или явно принять. Двойной щелчок — переход к месту проблемы. "
                               "Исходные файлы не изменяются: пакет собирается из копий в выходной папке.")))
        top = QHBoxLayout()
        self.lbl_sum = QLabel("")
        self.lbl_sum.setStyleSheet("font-weight:600")
        top.addWidget(self.lbl_sum, 1)
        self.cmb = QComboBox()
        for t, k in ((tr("Все"), ""), (tr("Проблемы"), "red"), (tr("Проверить"), "yellow"), (tr("Информация"), "info"), (tr("Непринятые"), "open")):
            self.cmb.addItem(t, k)
        self.cmb.currentIndexChanged.connect(self.fill)
        top.addWidget(self.cmb)
        top.addWidget(button("Обновить проверку", "", self.refresh))
        root.addLayout(top)
        split = QSplitter(Qt.Vertical)
        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels([tr("Уровень"), tr("Где"), tr("Описание"), tr("Принято, не исправлять")])
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tbl.setColumnWidth(0, 110)
        self.tbl.setColumnWidth(1, 260)
        self.tbl.setColumnWidth(3, 160)
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl.setWordWrap(True)
        self.tbl.doubleClicked.connect(self.goto)
        self.tbl.itemChanged.connect(self.on_accept_changed)
        split.addWidget(self.tbl)

        low = QWidget()
        ll = QVBoxLayout(low)
        ll.setContentsMargins(0, 0, 0, 0)
        br = QHBoxLayout()
        self.btn_build = button("▶  Собрать пакет", "Создать папки, файлы, опись, отчёт и архив в выходной папке", self.build)
        self.btn_build.setObjectName("go")
        self.btn_cancel = button("Отмена", "", self.cancel, danger=True)
        self.btn_cancel.setEnabled(False)
        br.addWidget(self.btn_build)
        br.addWidget(self.btn_cancel)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1)
        br.addWidget(self.bar, 1)
        ll.addLayout(br)
        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        ll.addWidget(self.lbl_status)
        ar = QHBoxLayout()
        self.btn_folder = button("Открыть папку", "", lambda: self.result and open_path(disp(self.result["dir"])))
        self.btn_opis = button("Открыть опись", "", lambda: self.result and open_path(disp(Path(self.result["dir"]) / "00_Опись_приложений.pdf")))
        self.btn_report = button("Открыть отчёт проверки", "", lambda: self.result and open_path(disp(Path(self.result["dir"]) / "_Отчёт_проверки.pdf")))
        self.btn_zip = button("Показать архив", "", lambda: self.result and open_path(disp(self.result["zips"][0]["path"]), select=True))
        self.btn_copy = button("Скопировать текст перечня", "", self.copy_list)
        self.btn_new = button("＋ Новый проект", "Начать следующее дело с чистого окна", self.mw.new_project)
        for b in (self.btn_folder, self.btn_opis, self.btn_report, self.btn_zip, self.btn_copy):
            b.setEnabled(False)
            ar.addWidget(b)
        ar.addStretch(1)
        ar.addWidget(self.btn_new)
        ll.addLayout(ar)
        vh = QHBoxLayout()
        vh.addWidget(QLabel("<b>" + tr("Версии пакета") + "</b>"))
        vh.addStretch(1)
        vh.addWidget(button("Сравнить две выбранные", "Добавленные, удалённые и изменённые файлы между версиями", self.compare))
        ll.addLayout(vh)
        self.lst_builds = QListWidget()
        self.lst_builds.setSelectionMode(QListWidget.ExtendedSelection)
        self.lst_builds.setMaximumHeight(110)
        self.lst_builds.itemDoubleClicked.connect(lambda it: open_path(it.data(Qt.UserRole)))
        ll.addWidget(self.lst_builds)
        split.addWidget(low)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)
        self._loading = False

    def on_show(self):
        self.refresh()

    def refresh(self) -> None:
        try:
            pl = packager.plan(self.mw.project) if self.mw.project.get("items") else None
        except Exception:  # noqa: BLE001
            pl = None
        self.plan = pl
        self.warnings = packager.all_warnings(self.mw.project, pl)
        for a in self.mw.project.get("rescan_alerts", []):
            self.warnings.insert(0, {**a, "where": "папка", "key": packager.warning_key(a),
                                     "accepted": packager.warning_key(a) in set(self.mw.project.get("accepted_warnings", []))})
        self.fill()
        self.lst_builds.clear()
        for b in reversed(self.mw.project.get("builds", [])):
            it = QListWidgetItem(f"№ {b['n']} · {b['time']} · {Path(b['dir']).name} · {tr('файлов')}: {len(b.get('files', {}))}")
            it.setData(Qt.UserRole, b["dir"])
            it.setData(Qt.UserRole + 1, b["n"])
            self.lst_builds.addItem(it)

    def fill(self) -> None:
        flt = self.cmb.currentData()
        ws = [w for w in self.warnings if not flt or w["level"] == flt or (flt == "open" and not w["accepted"])]
        self._loading = True
        self.tbl.setRowCount(len(ws))
        for i, w in enumerate(ws):
            fg, bg = status_colors(w["level"])
            a = QTableWidgetItem(f"{status_icon(w['level'])} {tr(LEVELS.get(w['level'], w['level']))}")
            a.setForeground(fg)
            a.setBackground(bg)
            a.setData(Qt.UserRole, w)
            self.tbl.setItem(i, 0, a)
            self.tbl.setItem(i, 1, QTableWidgetItem(str(w.get("where", ""))))
            t = QTableWidgetItem(w["text"])
            t.setToolTip(w["text"])
            self.tbl.setItem(i, 2, t)
            c = QTableWidgetItem("")
            if w["level"] != "info":
                c.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                c.setCheckState(Qt.Checked if w["accepted"] else Qt.Unchecked)
            self.tbl.setItem(i, 3, c)
        self.tbl.resizeRowsToContents()
        self._loading = False
        self.update_summary()

    def update_summary(self) -> None:
        acc = set(self.mw.project.get("accepted_warnings", []))
        reds = sum(1 for w in self.warnings if w["level"] == "red" and w["key"] not in acc)
        yel = sum(1 for w in self.warnings if w["level"] == "yellow" and w["key"] not in acc)
        inf = sum(1 for w in self.warnings if w["level"] == "info")
        self.lbl_sum.setTextFormat(Qt.RichText)
        self.lbl_sum.setText(
            f"<span style='background:#c62828;color:#fff;padding:3px 8px'>&nbsp;! {tr('Проблемы')}: {reds}&nbsp;</span>&nbsp;&nbsp;"
            f"<span style='background:#f2b705;color:#1a1a1a;padding:3px 8px'>&nbsp;? {tr('Проверить')}: {yel}&nbsp;</span>&nbsp;&nbsp;"
            f"<span style='background:#1f4fb5;color:#fff;padding:3px 8px'>&nbsp;i {tr('Информация')}: {inf}&nbsp;</span>"
            + ("&nbsp;&nbsp;<b style='color:#0b6b2c'>✓ " + tr("Можно собирать") + "</b>" if reds == 0 else ""))

    def on_accept_changed(self, item) -> None:
        if self._loading or item.column() != 3:
            return
        w = self.tbl.item(item.row(), 0).data(Qt.UserRole)
        acc = set(self.mw.project.setdefault("accepted_warnings", []))
        self.mw.push_undo()
        if item.checkState() == Qt.Checked:
            acc.add(w["key"])
            P.log_decision(self.mw.project, "Предупреждение принято без исправления", w["text"][:200])
        else:
            acc.discard(w["key"])
        self.mw.project["accepted_warnings"] = sorted(acc)
        w["accepted"] = w["key"] in acc
        self.mw.mark_dirty()
        self.update_summary()

    def goto(self, index) -> None:
        w = self.tbl.item(index.row(), 0).data(Qt.UserRole)
        if w.get("doc"):
            self.mw.go_step(3)
            self.mw.pages[3].select_doc(w["doc"])
        elif w.get("item"):
            self.mw.go_step(4)
            items = self.mw.project.get("items", [])
            for r, it in enumerate(items):
                if str(it["number"]) == str(w["item"]):
                    self.mw.pages[4].tbl.selectRow(r)
                    break
        elif w.get("hash"):
            self.mw.go_step(3)
            self.mw.pages[3].show_file_in_preview(w["hash"])
        elif w.get("where") in ("текст документа", "основной документ"):
            self.mw.go_step(2)
        elif w.get("where") in ("чек-лист", "перечень"):
            self.mw.go_step(4)

    # ------------------------------------------------------------------ сборка
    def build(self) -> None:
        pr = self.mw.project
        if not pr.get("items"):
            warn(self, "Сборка", "Перечень пуст — сначала выполните анализ и сопоставление.")
            return
        msg = self.mw.validate_sources()
        if msg:
            warn(self, "Сборка", msg)
            return
        self.refresh()
        reds = [w for w in self.warnings if w["level"] == "red" and not w["accepted"]]
        if reds:
            r = ask(self, "Есть красные предупреждения", tr("Не решено проблем: {0}.\nПервая: {1}\n\nСобрать пакет с предупреждениями?").format(len(reds), reds[0]["text"][:200]),
                    ("Собрать с предупреждениями", "Отмена"), default=1)
            if r != 0:
                return
        overwrite = "version"
        from ...packager import package_name
        name = package_name(pr)
        out = Path(pr["output_dir"])
        if (out / name).exists() or (out / (name + ".zip")).exists():
            r = ask(self, "Пакет уже есть", "В выходной папке уже есть пакет с таким именем.", ("Новая версия", "Перезаписать", "Отмена"))
            if r == 2:
                return
            overwrite = "version" if r == 0 else "overwrite"
        pl = packager.plan(pr)
        self.btn_build.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.bar.setRange(0, 0)
        self.lbl_status.setText(tr("Сборка…"))
        self.mw.ensure_cache()
        w = FuncWorker(self._do_build, pr, pl, overwrite, with_progress=True)
        w.progress.connect(self.on_progress)
        w.done.connect(self.on_done)
        w.failed.connect(self.on_failed)
        self.worker = w
        self.mw.workers.append(w)
        w.start()

    @staticmethod
    def _do_build(pr, pl, overwrite, progress=None, cancel=None):
        return packager.build(pr, pl, progress=lambda a, b, m: progress((a, b), m), cancel=cancel, overwrite=overwrite)

    def on_progress(self, ab, msg) -> None:
        a, b = ab
        if b and b > 1:
            self.bar.setRange(0, b)
            self.bar.setValue(a)
        self.lbl_status.setText(msg)

    def on_done(self, res) -> None:
        self.result = res
        self.bar.setRange(0, 1)
        self.bar.setValue(1)
        self.btn_build.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        for b in (self.btn_folder, self.btn_opis, self.btn_report, self.btn_zip, self.btn_copy):
            b.setEnabled(True)
        zs = res["zips"]
        txt = tr("Пакет собран: ") + disp(res["dir"]) + "\n" + "\n".join(
            f"{Path(z['path']).name} — {z['size'] / 1048576:.2f} МБ, {tr('файлов')} {z['files']}, {tr('контрольная распаковка: успешно')}" +
            (tr(" — БОЛЬШЕ ЛИМИТА") if z["over_limit"] else "") for z in zs)
        self.lbl_status.setText(txt)
        P.log_decision(self.mw.project, "Пакет собран", disp(res["dir"]))
        self.mw.mark_dirty()
        self.mw.autosave()
        self.refresh()
        if len(zs) > 1:
            info(self, "Архив разделён", tr("Пакет больше лимита архива — создано {0} самостоятельных архива по границам пунктов.").format(len(zs)))

    def on_failed(self, msg) -> None:
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.btn_build.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.lbl_status.setText(tr("Сборка не выполнена: ") + msg + tr(" Частично собранный пакет удалён, проект не повреждён."))
        warn(self, "Сборка не выполнена", msg)

    def cancel(self) -> None:
        if self.worker:
            self.worker.cancel()

    def copy_list(self) -> None:
        QGuiApplication.clipboard().setText(listing.list_plain_text(self.mw.project.get("items", [])))
        self.mw.status("Текст перечня скопирован")

    def compare(self) -> None:
        sel = self.lst_builds.selectedItems()
        if len(sel) != 2:
            warn(self, "Сравнение", "Выберите две версии пакета (Ctrl+клик).")
            return
        builds = {b["n"]: b for b in self.mw.project.get("builds", [])}
        a, b = sorted((builds[sel[0].data(Qt.UserRole + 1)], builds[sel[1].data(Qt.UserRole + 1)]), key=lambda x: x["n"])
        fa, fb = a.get("files", {}), b.get("files", {})
        added = sorted(set(fb) - set(fa))
        removed = sorted(set(fa) - set(fb))
        changed = sorted(k for k in set(fa) & set(fb) if fa[k] != fb[k])
        lines = [f"{tr('Версия')} {a['n']} → {b['n']}", ""]
        lines += [tr("Добавлены:")] + [f"  + {x}" for x in added] or []
        lines += ["", tr("Удалены:")] + [f"  − {x}" for x in removed]
        lines += ["", tr("Изменены:")] + [f"  ~ {x}" for x in changed]
        from ..dialogs import TextDialog
        TextDialog(self, tr("Сравнение версий пакета"), "\n".join(lines)).exec()
