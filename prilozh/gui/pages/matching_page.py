"""Шаг 4. Сопоставление: слева пункты перечня и документы с цветом статуса, по центру привязанные файлы и кандидаты
с объяснением, справа предпросмотр с подсветкой номера и даты, внизу лоток «Непривязанные файлы» (перетаскивание)."""
from __future__ import annotations

import os

from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QColor, QDrag, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from ... import doctypes, matcher
from ...dates import iso_to_ru
from ..common import big, button, hint, is_dark, status_colors, status_icon, status_of_doc, tr, warn
from ..preview import PreviewWidget

MIME = "application/x-prilozh-file"


class DocTree(QTreeWidget):
    """Дерево «пункт → документ», принимает перетаскивание файлов из лотка."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DropOnly)

    def dragEnterEvent(self, e):  # noqa: N802
        if e.mimeData().hasFormat(MIME):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):  # noqa: N802
        it = self.itemAt(e.position().toPoint())
        if e.mimeData().hasFormat(MIME) and it is not None and it.data(0, Qt.UserRole):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):  # noqa: N802
        it = self.itemAt(e.position().toPoint())
        if not it:
            return
        target = bytes(e.mimeData().data(MIME)).decode("utf-8")
        did = it.data(0, Qt.UserRole)
        if did and did.startswith("D"):
            self.page.mw.bind(did, target)
            self.page.select_doc(did)
        e.acceptProposedAction()


class Tray(QListWidget):
    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)

    def startDrag(self, actions):  # noqa: N802
        it = self.currentItem()
        if not it or not it.data(Qt.UserRole):
            return
        md = QMimeData()
        md.setData(MIME, it.data(Qt.UserRole).encode("utf-8"))
        md.setText(it.text())
        drag = QDrag(self)
        drag.setMimeData(md)
        drag.exec(Qt.CopyAction)


class CandList(QListWidget):
    """Список кандидатов — тоже можно перетаскивать на другой документ."""

    def startDrag(self, actions):  # noqa: N802
        it = self.currentItem()
        if not it or not it.data(Qt.UserRole):
            return
        md = QMimeData()
        md.setData(MIME, it.data(Qt.UserRole).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(md)
        drag.exec(Qt.CopyAction)


class MatchingPage(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.cur_doc: str | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        head = QHBoxLayout()
        head.addWidget(big(tr("Сопоставление документов и файлов")))
        head.addStretch(1)
        self.cmb_filter = QComboBox()
        for t, k in ((tr("Все документы"), "all"), (tr("Требуют решения"), "todo"), (tr("Только проблемы"), "red")):
            self.cmb_filter.addItem(t, k)
        self.cmb_filter.currentIndexChanged.connect(self.fill_tree)
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText(tr("Поиск документа…"))
        self.ed_search.textChanged.connect(self.fill_tree)
        head.addWidget(self.ed_search)
        head.addWidget(self.cmb_filter)
        head.addWidget(button("Принять все зелёные", "Подтвердить все автоматические (зелёные) привязки", self.accept_green, primary=True))
        root.addLayout(head)
        root.addWidget(hint(tr("✓ — готово, ? — проверить (подтвердите одним кликом или Enter), ! — проблема/файл не найден, — — исключено. "
                               "Файл можно перетащить из лотка внизу или из списка кандидатов на документ слева.")))

        split = QSplitter(Qt.Horizontal)
        # слева
        self.tree = DocTree(self)
        self.tree.setHeaderHidden(True)
        self.tree.itemSelectionChanged.connect(self.on_tree_select)
        split.addWidget(self.tree)
        # центр
        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(4, 0, 4, 0)
        self.lbl_doc = QLabel(tr("Выберите документ слева"))
        self.lbl_doc.setWordWrap(True)
        self.lbl_doc.setStyleSheet("font-weight:600; font-size: 11pt")
        cl.addWidget(self.lbl_doc)
        self.lbl_warn = QLabel("")
        self.lbl_warn.setWordWrap(True)
        self.lbl_warn.setTextFormat(Qt.RichText)
        cl.addWidget(self.lbl_warn)
        cl.addWidget(QLabel("<b>" + tr("Привязанные файлы") + "</b>"))
        self.lst_bound = QListWidget()
        self.lst_bound.setMaximumHeight(150)
        self.lst_bound.itemSelectionChanged.connect(lambda: self.preview_item(self.lst_bound.currentItem()))
        cl.addWidget(self.lst_bound)
        bb = QHBoxLayout()
        bb.addWidget(button("Принять (Enter)", "Подтвердить предложенную привязку", self.accept_current, primary=True))
        bb.addWidget(button("Отвязать (Del)", "Убрать привязку", self.unbind_current))
        bb.addWidget(button("Не тот файл", "Отвязать и больше не предлагать эту пару", self.reject_current, danger=True))
        bb.addWidget(button("Страницы…", "Выбрать страницы файла для этого документа", self.choose_pages))
        bb.addWidget(button("Порядок…", "Порядок фото/страниц (для серии фото)", self.series_order))
        bb.addStretch(1)
        cl.addLayout(bb)
        cl.addWidget(QLabel("<b>" + tr("Кандидаты") + "</b>"))
        self.lst_cand = CandList()
        self.lst_cand.setDragEnabled(True)
        self.lst_cand.itemSelectionChanged.connect(lambda: self.preview_item(self.lst_cand.currentItem()))
        self.lst_cand.itemDoubleClicked.connect(lambda it: self.bind_item(it))
        cl.addWidget(self.lst_cand, 1)
        cb = QHBoxLayout()
        cb.addWidget(button("Привязать выбранного кандидата", "", lambda: self.bind_item(self.lst_cand.currentItem())))
        cb.addWidget(button("Указать файл…", "Выбрать файл из проиндексированных или с диска", self.pick_file))
        cb.addStretch(1)
        cl.addLayout(cb)
        self.lbl_delivery = QLabel("")
        self.lbl_delivery.setWordWrap(True)
        cl.addWidget(self.lbl_delivery)
        self.btn_delivery = button("Приложить подтверждение вручения", "Приложить почтовое уведомление/письмо о получении вместе с документом", self.attach_delivery)
        self.btn_delivery.hide()
        cl.addWidget(self.btn_delivery)
        split.addWidget(center)
        # справа
        self.preview = PreviewWidget()
        self.preview.ocrRequested.connect(self.ocr_more)
        split.addWidget(self.preview)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 4)
        split.setStretchFactor(2, 5)
        split.setSizes([330, 420, 560])

        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        trh = QHBoxLayout()
        self.lbl_tray = QLabel("<b>" + tr("Непривязанные файлы") + "</b>")
        trh.addWidget(self.lbl_tray)
        self.chk_show_never = QComboBox()
        self.chk_show_never.addItem(tr("Без «не прикладывать»"), False)
        self.chk_show_never.addItem(tr("Показать и «не прикладывать»"), True)
        self.chk_show_never.currentIndexChanged.connect(self.fill_tray)
        trh.addStretch(1)
        trh.addWidget(self.chk_show_never)
        trh.addWidget(button("В реестр новым пунктом", "Добавить выбранный файл в реестр и перечень новым пунктом", lambda: self.tray_to_registry(True)))
        trh.addWidget(button("Привязать к выбранному", "Привязать выбранный файл к документу, выбранному слева", self.tray_bind))
        trh.addWidget(button("Не прикладывать", "Пометить «никогда не прикладывать»", self.tray_never))
        bl.addLayout(trh)
        self.lbl_hints = QLabel("")
        self.lbl_hints.setWordWrap(True)
        bl.addWidget(self.lbl_hints)
        self.tray = Tray()
        self.tray.itemSelectionChanged.connect(lambda: self.preview_item(self.tray.currentItem()))
        self.tray.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tray.customContextMenuRequested.connect(self.tray_menu)
        bl.addWidget(self.tray, 1)
        vs = QSplitter(Qt.Vertical)
        vs.addWidget(split)
        vs.addWidget(bottom)
        vs.setStretchFactor(0, 4)
        vs.setStretchFactor(1, 1)
        vs.setSizes([560, 170])
        root.addWidget(vs, 1)
        QShortcut(QKeySequence(Qt.Key_Return), self.lst_bound, activated=self.accept_current)
        QShortcut(QKeySequence(Qt.Key_Return), self.tree, activated=self.accept_current)
        QShortcut(QKeySequence(Qt.Key_Delete), self.lst_bound, activated=self.unbind_current)

    # ------------------------------------------------------------------ данные
    def on_show(self):
        self.refresh()

    def refresh(self) -> None:
        self.fill_tree()
        self.fill_tray()
        if self.cur_doc:
            self.show_doc(self.cur_doc, keep_preview=True)

    def fill_tree(self) -> None:
        pr = self.mw.project
        reg = {d["id"]: d for d in pr.get("registry", [])}
        flt = self.cmb_filter.currentData()
        q = self.ed_search.text().lower().strip()
        dark = is_dark()
        self.tree.blockSignals(True)
        self.tree.clear()
        in_items = set()
        sel_item = None

        def add_doc(parent, d):
            nonlocal sel_item
            st = status_of_doc(d)
            if flt == "todo" and st in ("green", "confirmed", "excluded", "absent"):
                return None
            if flt == "red" and st != "red":
                return None
            if q and q not in d["title"].lower():
                return None
            files = d.get("files", [])
            conf = max([b.get("conf") or 0 for b in files] or [0])
            txt = f"{status_icon(st)}  {d['title']}" + (f"  · {conf}%" if files and st in ("green", "yellow") else "")
            it = QTreeWidgetItem(parent, [txt])
            it.setData(0, Qt.UserRole, d["id"])
            fg, bg = status_colors(st, dark)
            it.setForeground(0, fg)
            it.setBackground(0, bg)
            tips = [w["text"] for w in d.get("match_warnings", [])]
            if files:
                tips.insert(0, ", ".join(self.mw.file_label(b["target"]) for b in files))
            it.setToolTip(0, "\n".join(tips))
            if d["id"] == self.cur_doc:
                sel_item = it
            return it

        for it in pr.get("items", []):
            docs = [reg[x] for x in it.get("doc_ids", []) if x in reg]
            in_items.update(x["id"] for x in docs)
            sts = [status_of_doc(d) for d in docs]
            worst = "red" if "red" in sts else "yellow" if "yellow" in sts else "green" if docs else "red"
            node = QTreeWidgetItem(self.tree, [f"{it['number']}. {it['text'][:110]}"])
            node.setData(0, Qt.UserRole, f"I{it['number']}")
            node.setForeground(0, status_colors(worst, dark)[0])
            f = node.font(0)
            f.setBold(True)
            node.setFont(0, f)
            node.setToolTip(0, it["text"])
            for d in docs:
                add_doc(node, d)
            if node.childCount() == 0 and (flt != "all" or q):
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(node))
            else:
                node.setExpanded(True)
        rest = [d for d in pr.get("registry", []) if d["id"] not in in_items]
        if rest:
            node = QTreeWidgetItem(self.tree, [tr("Не в перечне (упомянуты в тексте или добавлены)")])
            f = node.font(0)
            f.setBold(True)
            node.setFont(0, f)
            for d in rest:
                add_doc(node, d)
            node.setExpanded(flt != "all")
            if node.childCount() == 0:
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(node))
        self.tree.blockSignals(False)
        if sel_item is not None:
            self.tree.setCurrentItem(sel_item)

    def fill_tray(self) -> None:
        from ..main_window import best_name
        pr = self.mw.project
        show_never = self.chk_show_never.currentData()
        self.tray.clear()
        ub = matcher.unbound_files(pr) if pr.get("files") else []
        n = 0
        struck_nums = {x for s in pr.get("analysis", {}).get("struck", []) for x in s.get("numbers", [])}
        versions = {t: d for d in pr.get("registry", []) for t in d.get("versions", [])}
        for h in ub:
            r = pr["files"][h]
            if r.get("never") and not show_never:
                continue
            if r.get("kind") in ("zip", "7z", "rar") and r.get("derived"):
                continue
            req = r.get("req") or {}
            desc = []
            if req.get("type_id"):
                desc.append(doctypes.by_id(req["type_id"]).name)
            if req.get("numbers"):
                desc.append("№ " + req["numbers"][0])
            if req.get("date"):
                desc.append("от " + iso_to_ru(req["date"]))
            note = ""
            if h in versions:
                note = tr(" [версия: ") + versions[h]["title"] + "]"
            if req.get("numbers") and req["numbers"][0] in struck_nums:
                note += tr(" [ссылка на него в зачёркнутом тексте]")
            if r.get("never"):
                note += tr(" [не прикладывать]")
            if r.get("status") != "ok" or any(w["level"] == "red" for w in r.get("warnings", [])):
                note += " ⚠ " + "; ".join(w["text"] for w in r.get("warnings", []) if w["level"] == "red")[:120]
            it = QListWidgetItem(f"{best_name(r)}  —  {' '.join(desc) or tr('реквизиты не распознаны')}{note}")
            it.setData(Qt.UserRole, h)
            it.setToolTip("\n".join(r.get("paths", [])))
            if r.get("never"):
                it.setForeground(QColor("#888"))
            self.tray.addItem(it)
            n += 1
        self.lbl_tray.setText("<b>" + tr("Непривязанные файлы") + f" ({n})</b>")
        hints = [h["text"] for h in pr.get("related_hints", [])]
        self.lbl_hints.setText(("💡 " + "<br/>💡 ".join(hints)) if hints else "")

    # ------------------------------------------------------------------ документ
    def on_tree_select(self) -> None:
        it = self.tree.currentItem()
        if not it:
            return
        key = it.data(0, Qt.UserRole)
        if key and key.startswith("D"):
            self.show_doc(key)
        elif key and key.startswith("I") and it.childCount():
            self.show_doc(it.child(0).data(0, Qt.UserRole))

    def select_doc(self, did: str) -> None:
        self.cur_doc = did
        self.fill_tree()
        self.show_doc(did)

    def show_doc(self, did: str, keep_preview: bool = False) -> None:
        d = self.mw.doc(did)
        if not d:
            return
        self.cur_doc = did
        st = status_of_doc(d)
        self.lbl_doc.setText(f"{status_icon(st)} {d['title']}" + (f"\n{tr('Автор')}: {d['author']}" if d.get("author") else ""))
        ws = d.get("match_warnings", [])
        colors = {"red": "#b3261e", "yellow": "#8a6400", "info": "#2e4e8f"}
        self.lbl_warn.setText("<br/>".join(f"<span style='color:{colors.get(w['level'], '#333')}'>{status_icon(w['level'])} {w['text']}</span>" for w in ws))
        self.lst_bound.clear()
        for b in d.get("files", []):
            state = {"auto": tr("принято автоматически"), "proposed": tr("предложено — подтвердите"), "confirmed": tr("подтверждено"),
                     "manual": tr("вручную")}.get(b.get("state"), b.get("state"))
            conf = f"{b['conf']}% · " if b.get("conf") is not None else ""
            pages = f" · стр. {', '.join(str(p + 1) for p in b['pages'][:10])}" if b.get("pages") else ""
            it = QListWidgetItem(f"{self.mw.file_label(b['target'])}\n    {conf}{state}{pages} · {'; '.join(b.get('explain', []))}")
            it.setData(Qt.UserRole, b["target"])
            stt = "green" if b.get("state") in ("auto", "confirmed", "manual") else "yellow"
            fg, bg = status_colors(stt, is_dark())
            it.setBackground(bg)
            self.lst_bound.addItem(it)
        self.lst_cand.clear()
        bound = {b["target"] for b in d.get("files", [])}
        vers = set(d.get("versions", []))
        for c in d.get("candidates", []):
            if c["target"] in bound:
                continue
            tag = tr(" [версия]") if c["target"] in vers else ""
            it = QListWidgetItem(f"{self.mw.file_label(c['target'])}{tag}\n    {c['conf']}% · {'; '.join(c['explain'])}")
            it.setData(Qt.UserRole, c["target"])
            self.lst_cand.addItem(it)
        if not d.get("candidates") and not d.get("files"):
            self.lst_cand.addItem(QListWidgetItem(tr("Кандидатов нет — перетащите файл из лотка или нажмите «Указать файл…»")))
        dl = d.get("delivery", [])
        if dl:
            self.lbl_delivery.setText("📮 " + tr("Найдено подтверждение вручения: ") + ", ".join(self.mw.file_label(h) for h in dl))
            self.btn_delivery.show()
        else:
            self.lbl_delivery.setText("")
            self.btn_delivery.hide()
        if not keep_preview:
            if self.lst_bound.count():
                self.lst_bound.setCurrentRow(0)
            elif self.lst_cand.count() and self.lst_cand.item(0).data(Qt.UserRole):
                self.lst_cand.setCurrentRow(0)
            else:
                self.preview.clear(tr("Файл не выбран"))

    def doc_terms(self, d: dict) -> list[str]:
        terms = [n["num"] for n in d.get("numbers", [])]
        if d.get("date"):
            terms.append(iso_to_ru(d["date"]))
            y, m, dd = d["date"].split("-")
            terms.append(f"{int(dd)}.{m}.{y}")
        return terms

    def preview_item(self, it) -> None:
        if not it or not it.data(Qt.UserRole):
            return
        target = it.data(Qt.UserRole)
        d = self.mw.doc(self.cur_doc) if self.cur_doc else None
        self.show_file_in_preview(target, self.doc_terms(d) if d else [])

    def show_file_in_preview(self, target: str, terms: list[str] | None = None) -> None:
        h = target.split("#")[0]
        rec = self.mw.project["files"].get(h)
        if not rec or not rec.get("paths"):
            return
        pages = None
        if "#" in target:
            pages = rec["segments"][int(target.split("#")[1])]["pages"]
        cache = self.mw.ensure_cache()
        cached = cache.get(h)
        path = rec["paths"][0]
        if not os.path.exists(path):
            self.preview.clear(tr("Файл недоступен: ") + path)
            return
        if not terms:
            req = rec.get("req") or {}
            terms = list(req.get("numbers", [])) + ([iso_to_ru(req["date"])] if req.get("date") else [])
        self.preview.show_file(path, rec.get("kind", ""), terms, cached["extract"] if cached else None, h, pages,
                               title=self.mw.file_label(target))

    # ------------------------------------------------------------------ действия
    def accept_current(self) -> None:
        if not self.cur_doc:
            return
        it = self.lst_bound.currentItem()
        self.mw.confirm(self.cur_doc, it.data(Qt.UserRole) if it else None)
        self._next_todo()

    def _next_todo(self) -> None:
        """После решения — к следующему документу, требующему внимания."""
        reg = self.mw.project.get("registry", [])
        order = [x for it in self.mw.project.get("items", []) for x in it.get("doc_ids", [])] + [d["id"] for d in reg]
        seen = []
        for x in order:
            if x not in seen:
                seen.append(x)
        try:
            k = seen.index(self.cur_doc)
        except ValueError:
            k = -1
        for x in seen[k + 1:] + seen[:k + 1]:
            d = self.mw.doc(x)
            if d and status_of_doc(d) in ("yellow", "red") and d["status"] not in ("excluded", "absent"):
                self.select_doc(x)
                return
        self.select_doc(self.cur_doc)

    def unbind_current(self) -> None:
        it = self.lst_bound.currentItem()
        if self.cur_doc and it:
            self.mw.unbind(self.cur_doc, it.data(Qt.UserRole))

    def reject_current(self) -> None:
        it = self.lst_bound.currentItem() or self.lst_cand.currentItem()
        if self.cur_doc and it and it.data(Qt.UserRole):
            self.mw.reject(self.cur_doc, it.data(Qt.UserRole))
            self.select_doc(self.cur_doc)

    def bind_item(self, it) -> None:
        if self.cur_doc and it and it.data(Qt.UserRole):
            self.mw.bind(self.cur_doc, it.data(Qt.UserRole))
            self.select_doc(self.cur_doc)

    def accept_green(self) -> None:
        n = self.mw.accept_all_green()
        self.mw.status(tr("Подтверждено зелёных привязок: ") + str(n))

    def choose_pages(self) -> None:
        it = self.lst_bound.currentItem()
        if not self.cur_doc or not it:
            return
        target = it.data(Qt.UserRole)
        rec = self.mw.project["files"].get(target.split("#")[0], {})
        n = rec.get("page_count") or 0
        if n < 2:
            warn(self, "Страницы", "В файле одна страница.")
            return
        cur = ""
        d = self.mw.doc(self.cur_doc)
        b = next((x for x in d["files"] if x["target"] == target), {})
        if b.get("pages"):
            cur = ",".join(str(p + 1) for p in b["pages"])
        text, ok = QInputDialog.getText(self, tr("Страницы файла"), tr("Страницы для этого документа (например: 1-3, 5). Всего страниц: ") + str(n), text=cur or f"1-{n}")
        if not ok:
            return
        pages = parse_pages(text, n)
        if not pages:
            return
        if rec.get("signed"):
            warn(self, "Подписанный файл", "Файл подписан ЭЦП: при выделении страниц подпись перестанет действовать, поэтому в пакет файл попадёт целиком.")
        self.mw.push_undo()
        b["pages"] = pages
        b["state"] = "manual"
        from ... import project as P
        P.log_decision(self.mw.project, "Выбраны страницы", f"{d['title']}: {text}")
        self.mw.after_decision()

    def series_order(self) -> None:
        it = self.lst_bound.currentItem()
        if not it:
            return
        h = it.data(Qt.UserRole).split("#")[0]
        files = self.mw.project["files"]
        rec = files.get(h, {})
        if not rec.get("series"):
            warn(self, "Порядок", "Это не серия фото по страницам.")
            return
        sid = rec["series"]["id"]
        members = sorted([r for r in files.values() if r.get("series", {}).get("id") == sid], key=lambda r: r["series"]["pos"])
        if rec.get("order"):
            members.sort(key=lambda r: rec["order"].index(r["hash"]) if r["hash"] in rec["order"] else 999)
        from ..dialogs import OrderDialog
        dlg = OrderDialog(self, [(r["hash"], r["name"] + (f"  ({r['meta'].get('exif_datetime', '')})" if r.get("meta", {}).get("exif_datetime") else "")) for r in members],
                          note=rec["series"].get("order", ""))
        if dlg.exec():
            self.mw.push_undo()
            rec["order"] = dlg.result_order()
            from ... import project as P
            P.log_decision(self.mw.project, "Порядок страниц", rec["name"])
            self.mw.after_decision()

    def pick_file(self) -> None:
        if not self.cur_doc:
            return
        from ..dialogs import FilePickDialog
        dlg = FilePickDialog(self, self.mw)
        if dlg.exec() and dlg.selected:
            self.mw.bind(self.cur_doc, dlg.selected)
            self.select_doc(self.cur_doc)
        elif dlg.add_from_disk:
            p, _ = QFileDialog.getOpenFileName(self, tr("Файл с диска"))
            if p:
                self.mw.project.setdefault("extra_files", []).append(p)
                self.mw.status(tr("Файл добавлен в источники — нажмите F5 (пересканировать), затем привяжите его"))

    def attach_delivery(self) -> None:
        d = self.mw.doc(self.cur_doc) if self.cur_doc else None
        if not d or not d.get("delivery"):
            return
        self.mw.push_undo()
        d["attach_delivery"] = list(d["delivery"])
        from ... import project as P
        P.log_decision(self.mw.project, "Приложено подтверждение вручения", d["title"])
        self.mw.after_decision()
        self.mw.status(tr("Подтверждение вручения будет приложено в ту же папку"))

    # ------------------------------------------------------------------ лоток
    def tray_selected(self) -> list[str]:
        return [it.data(Qt.UserRole) for it in self.tray.selectedItems() if it.data(Qt.UserRole)]

    def tray_bind(self) -> None:
        hs = self.tray_selected()
        if not hs or not self.cur_doc:
            warn(self, "Привязка", "Выберите документ слева и файл в лотке.")
            return
        for h in hs:
            self.mw.bind(self.cur_doc, h, replace=len(hs) == 1)
        self.select_doc(self.cur_doc)

    def tray_never(self) -> None:
        for h in self.tray_selected():
            rec = self.mw.project["files"].get(h, {})
            self.mw.set_never(h, not rec.get("never"))

    def tray_to_registry(self, new_item: bool) -> None:
        hs = self.tray_selected()
        if not hs:
            return
        last = None
        for h in hs:
            last = self.mw.add_doc_from_file(h, "" if new_item else None)
        if last:
            self.select_doc(last)

    def tray_menu(self, pos) -> None:
        it = self.tray.itemAt(pos)
        if not it:
            return
        m = QMenu(self)
        m.addAction(tr("Добавить в реестр и перечень новым пунктом"), lambda: self.tray_to_registry(True))
        m.addAction(tr("Добавить в реестр (без пункта)"), lambda: self.tray_to_registry(False))
        m.addAction(tr("Привязать к выбранному документу"), self.tray_bind)
        m.addAction(tr("Никогда не прикладывать / снять запрет"), self.tray_never)
        m.addSeparator()
        m.addAction(tr("Открыть в системной программе"), lambda: self.preview.open_external())
        m.exec(self.tray.viewport().mapToGlobal(pos))

    def ocr_more(self, h: str) -> None:
        rec = self.mw.project["files"].get(h)
        if not rec:
            return
        from ...extract import ocr_more_pages
        from ..workers import FuncWorker
        cache = self.mw.ensure_cache()
        cached = cache.get(h)
        if not cached:
            return
        self.mw.status("Распознаю остальные страницы…", 60000)

        def work():
            from pathlib import Path
            ex = ocr_more_pages(Path(rec["paths"][0]), cached["extract"])
            cached["extract"] = ex
            cached["mode"] = "full"
            cache.put(h, cached)
            from ...indexer import summarize
            return summarize({"name": rec["name"], "path": rec["paths"][0]}, ex, self.mw.project.get("parties"))

        w = FuncWorker(work)
        w.done.connect(lambda s: self._ocr_done(h, s))
        w.failed.connect(lambda m: warn(self, "Распознавание", m))
        self.mw.workers.append(w)
        w.start()

    def _ocr_done(self, h: str, s: dict) -> None:
        rec = self.mw.project["files"][h]
        rec.update(s)
        matcher.match_all(self.mw.project)
        self.mw.mark_dirty()
        self.mw.status("Страницы распознаны")
        self.refresh()
        self.show_file_in_preview(h)


def parse_pages(text: str, n: int) -> list[int]:
    out = []
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, _, b = part.partition("-")
            try:
                a_i, b_i = int(a), int(b or n)
            except ValueError:
                continue
            out.extend(range(a_i - 1, min(n, b_i)))
        else:
            try:
                k = int(part) - 1
            except ValueError:
                continue
            if 0 <= k < n:
                out.append(k)
    return sorted(set(p for p in out if 0 <= p < n))
