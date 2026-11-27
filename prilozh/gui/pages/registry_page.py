"""Шаг 3. Реестр и хронология: таблица документов с фильтрами, лента времени, текст иска с подсвеченными
ссылками (клик по строке — переход к месту упоминания), проверки текста, исключённое, зачёркнутое."""
from __future__ import annotations

import html
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget,
                               QTextBrowser, QToolButton, QVBoxLayout, QWidget)

from ... import doctypes
from ...analyzer import chronology
from ...dates import iso_to_ru
from ..common import big, button, hint, is_dark, status_colors, status_icon, status_of_doc, tr, warn

COLS = ["", "Дата", "Документ", "Автор → адресат", "В перечне", "Файл", "Упом.", "Источник"]
SRC = {"text": "текст", "list": "перечень", "folder": "папка", "manual": "вручную"}


class RegistryPage(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.cur_doc: str | None = None
        self.mention_idx = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        head = QHBoxLayout()
        head.addWidget(big(tr("Реестр документов и хронология")))
        head.addStretch(1)
        self.view_toggle = QComboBox()
        self.view_toggle.addItem(tr("Таблица"), "table")
        self.view_toggle.addItem(tr("Лента времени"), "timeline")
        self.view_toggle.currentIndexChanged.connect(self.fill)
        head.addWidget(self.view_toggle)
        exp = QToolButton()
        exp.setText(tr("Экспорт хронологии ▾"))
        exp.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(self)
        m.addAction(tr("В Excel (.xlsx)…"), lambda: self.export("xlsx"))
        m.addAction(tr("В Word (.docx)…"), lambda: self.export("docx"))
        exp.setMenu(m)
        head.addWidget(exp)
        root.addLayout(head)
        root.addWidget(hint(tr("Реестр собран из текста документа и перечня. Подтвердите, исключите или исправьте записи; клик по строке — переход к месту в тексте.")))
        # фильтры
        fr = QHBoxLayout()
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText(tr("Поиск по номеру, дате, названию…"))
        self.ed_search.textChanged.connect(self.fill)
        self.cmb_type = QComboBox()
        self.cmb_author = QComboBox()
        self.cmb_status = QComboBox()
        for t, k in ((tr("Все статусы"), ""), (tr("Предложен"), "proposed"), (tr("Подтверждён"), "confirmed"),
                     (tr("Исключён"), "excluded"), (tr("Отсутствующий"), "absent"), (tr("С сомнением"), "doubt")):
            self.cmb_status.addItem(t, k)
        self.ed_from = QLineEdit()
        self.ed_from.setPlaceholderText(tr("с ДД.ММ.ГГГГ"))
        self.ed_from.setMaximumWidth(110)
        self.ed_to = QLineEdit()
        self.ed_to.setPlaceholderText(tr("по ДД.ММ.ГГГГ"))
        self.ed_to.setMaximumWidth(110)
        for w in (self.cmb_type, self.cmb_author, self.cmb_status):
            w.currentIndexChanged.connect(self.fill)
        for w in (self.ed_from, self.ed_to):
            w.editingFinished.connect(self.fill)
        for w in (self.ed_search, self.cmb_type, self.cmb_author, self.cmb_status, self.ed_from, self.ed_to):
            fr.addWidget(w)
        root.addLayout(fr)

        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.tbl = QTableWidget(0, len(COLS))
        self.tbl.setHorizontalHeaderLabels([tr(c) for c in COLS])
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        self.tbl.setColumnWidth(0, 28)
        self.tbl.setColumnWidth(1, 90)
        self.tbl.setColumnWidth(3, 150)
        self.tbl.setColumnWidth(4, 70)
        self.tbl.setColumnWidth(5, 60)
        self.tbl.setColumnWidth(6, 50)
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl.setSelectionMode(QTableWidget.ExtendedSelection)
        self.tbl.itemSelectionChanged.connect(self.on_select)
        self.tbl.doubleClicked.connect(lambda _: self.edit())
        self.tbl.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tbl.customContextMenuRequested.connect(self.context_menu)
        ll.addWidget(self.tbl, 1)
        self.timeline = QListWidget()
        self.timeline.itemClicked.connect(lambda it: self.select_doc(it.data(Qt.UserRole)))
        self.timeline.hide()
        ll.addWidget(self.timeline, 1)
        br = QHBoxLayout()
        br.addWidget(button("Подтвердить", "Подтвердить выбранные документы", lambda: self.set_status("confirmed")))
        br.addWidget(button("Исключить", "Исключить из реестра (не прикладывать)", lambda: self.set_status("excluded")))
        br.addWidget(button("Вернуть", "Вернуть в «предложен»", lambda: self.set_status("proposed")))
        br.addWidget(button("Изменить…", "Исправить вид, номер, дату, автора, краткое содержание", self.edit))
        br.addWidget(button("Добавить вручную…", "Добавить документ, которого нет в тексте", self.add_manual))
        br.addStretch(1)
        self.lbl_count = QLabel("")
        br.addWidget(self.lbl_count)
        ll.addLayout(br)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rh = QHBoxLayout()
        self.lbl_text = QLabel(tr("Текст документа"))
        self.lbl_text.setStyleSheet("font-weight:600")
        rh.addWidget(self.lbl_text, 1)
        rh.addWidget(button("◀ упоминание", "Предыдущее место упоминания", lambda: self.jump(-1)))
        rh.addWidget(button("упоминание ▶", "Следующее место упоминания", lambda: self.jump(1)))
        rl.addLayout(rh)
        self.txt = QTextBrowser()
        self.txt.setOpenLinks(False)
        self.txt.anchorClicked.connect(self.on_anchor)
        rl.addWidget(self.txt, 1)
        self.lbl_detail = QLabel("")
        self.lbl_detail.setWordWrap(True)
        self.lbl_detail.setObjectName("hint")
        rl.addWidget(self.lbl_detail)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        self.bottom = QTabWidget()
        self.lst_checks = QListWidget()
        self.lst_checks.itemDoubleClicked.connect(lambda it: self.select_doc(it.data(Qt.UserRole)))
        self.lst_excl = QListWidget()
        self.lst_excl.setContextMenuPolicy(Qt.CustomContextMenu)
        self.lst_excl.customContextMenuRequested.connect(self.excl_menu)
        self.lst_struck = QListWidget()
        self.lst_absent = QListWidget()
        self.bottom.addTab(self.lst_checks, tr("Проверки текста"))
        self.bottom.addTab(self.lst_excl, tr("Исключено (НПА и пр.)"))
        self.bottom.addTab(self.lst_struck, tr("Из зачёркнутого текста"))
        self.bottom.addTab(self.lst_absent, tr("Упомянуты как отсутствующие"))
        vs = QSplitter(Qt.Vertical)
        vs.addWidget(split)
        vs.addWidget(self.bottom)
        vs.setStretchFactor(0, 4)
        vs.setStretchFactor(1, 1)
        root.addWidget(vs, 1)
        self._text_built = False

    # ------------------------------------------------------------------ данные
    def on_show(self):
        self.refresh()

    def refresh(self) -> None:
        reg = self.mw.project.get("registry", [])
        cur_t, cur_a = self.cmb_type.currentData(), self.cmb_author.currentData()
        for cmb, vals, cur, all_text in ((self.cmb_type, sorted({d["type_id"] for d in reg}), cur_t, tr("Все виды")),
                                         (self.cmb_author, sorted({d.get("author") or "" for d in reg} - {""}), cur_a, tr("Все авторы"))):
            cmb.blockSignals(True)
            cmb.clear()
            cmb.addItem(all_text, "")
            for v in vals:
                cmb.addItem(doctypes.by_id(v).name if cmb is self.cmb_type else v, v)
            i = cmb.findData(cur)
            cmb.setCurrentIndex(max(0, i))
            cmb.blockSignals(False)
        self._build_text()
        self.fill()
        self.fill_bottom()

    def _filtered(self) -> list[dict]:
        reg = self.mw.project.get("registry", [])
        q = self.ed_search.text().lower().strip()
        t, a, s = self.cmb_type.currentData(), self.cmb_author.currentData(), self.cmb_status.currentData()
        dfrom = _ru_to_iso(self.ed_from.text())
        dto = _ru_to_iso(self.ed_to.text())
        out = []
        for d in chronology(reg) if self.view_toggle.currentData() == "timeline" else reg:
            if q and q not in d["title"].lower() and q not in (d.get("summary") or "").lower():
                continue
            if t and d["type_id"] != t:
                continue
            if a and d.get("author") != a:
                continue
            if s == "doubt" and not d.get("flags", {}).get("merge_doubt"):
                continue
            if s and s != "doubt" and d["status"] != s:
                continue
            if dfrom and (d.get("date") or "") < dfrom:
                continue
            if dto and d.get("date") and d["date"] > dto:
                continue
            out.append(d)
        return out

    def fill(self) -> None:
        docs = self._filtered()
        timeline = self.view_toggle.currentData() == "timeline"
        self.tbl.setVisible(not timeline)
        self.timeline.setVisible(timeline)
        dark = is_dark()
        if timeline:
            self.timeline.clear()
            last = None
            for d in docs:
                date = iso_to_ru(d.get("date", "")) or tr("без даты")
                if date != last:
                    h = QListWidgetItem("— " + date + " —")
                    h.setFlags(Qt.NoItemFlags)
                    h.setForeground(QColor("#2f5bb7"))
                    self.timeline.addItem(h)
                    last = date
                who = " → ".join(x for x in (d.get("author", ""), d.get("addressee", "")) if x)
                it = QListWidgetItem(f"   {status_icon(status_of_doc(d))}  {d['title']}" + (f"   ({who})" if who else "") +
                                     (f"\n        {d.get('summary', '')[:160]}" if d.get("summary") else ""))
                it.setData(Qt.UserRole, d["id"])
                self.timeline.addItem(it)
        else:
            self.tbl.setRowCount(len(docs))
            for i, d in enumerate(docs):
                st = status_of_doc(d) if d["status"] not in ("excluded", "absent") else d["status"]
                fg, bg = status_colors(st, dark)
                nfiles = len(d.get("files", []))
                vals = [status_icon(st), iso_to_ru(d.get("date", "")), d["title"],
                        " → ".join(x for x in (d.get("author", ""), d.get("addressee", "")) if x),
                        ", ".join(map(str, d.get("list_items", []))) or tr("нет"), str(nfiles) if nfiles else "—",
                        str(len([m for m in d.get("mentions", []) if not m.get("in_list")])), tr(SRC.get(d.get("source"), d.get("source", "")))]
                for j, v in enumerate(vals):
                    it = QTableWidgetItem(v)
                    if j == 0:
                        it.setData(Qt.UserRole, d["id"])
                        it.setForeground(fg)
                        it.setBackground(bg)
                        it.setTextAlignment(Qt.AlignCenter)
                        it.setToolTip(tr({"green": "готово", "confirmed": "подтверждено", "yellow": "проверить", "red": "проблема или файл не найден",
                                          "excluded": "исключено", "absent": "упомянут как отсутствующий"}.get(st, st)))
                    if j == 2:
                        flags = d.get("flags", {})
                        tips = []
                        if flags.get("merge_doubt"):
                            it.setText(v + "  ⚠")
                            tips.append(tr("Упоминания объединены с сомнением — проверьте"))
                        if d.get("date_conflict"):
                            tips.append(tr("Разные даты в тексте: ") + ", ".join(iso_to_ru(x) for x in d.get("dates_seen", [])))
                        if flags.get("from_range"):
                            tips.append(tr("развёрнут из диапазона"))
                        if flags.get("component"):
                            tips.append(tr("входит в состав другого документа"))
                        if d.get("summary"):
                            tips.append(d["summary"][:300])
                        it.setToolTip("\n".join(tips))
                    if d["status"] == "excluded":
                        it.setForeground(QColor("#888"))
                    self.tbl.setItem(i, j, it)
        reg = self.mw.project.get("registry", [])
        self.lbl_count.setText(tr("Документов: {0} (подтверждено {1}, исключено {2})").format(
            len(reg), sum(1 for d in reg if d["status"] == "confirmed"), sum(1 for d in reg if d["status"] == "excluded")))

    def fill_bottom(self) -> None:
        an = self.mw.project.get("analysis", {})
        self.lst_checks.clear()
        for c in an.get("checks", []):
            it = QListWidgetItem(f"{status_icon(c['level'])}  {c['text']}")
            fg, _bg = status_colors(c["level"])
            it.setForeground(fg)
            it.setData(Qt.UserRole, c.get("doc"))
            self.lst_checks.addItem(it)
        for w in an.get("doc_warnings", []):
            it = QListWidgetItem(f"{status_icon(w['level'])}  {w['text']}")
            it.setForeground(status_colors(w["level"])[0])
            self.lst_checks.addItem(it)
        self.bottom.setTabText(0, tr("Проверки текста") + f" ({self.lst_checks.count()})")
        self.lst_excl.clear()
        for i, e in enumerate(an.get("excluded", [])):
            it = QListWidgetItem(f"— {e['type']} {' '.join('№ ' + n for n in e.get('numbers', []))} {iso_to_ru(e.get('date', ''))} · {e['reason']} · «{e.get('text', '')[:80]}»")
            it.setData(Qt.UserRole, i)
            self.lst_excl.addItem(it)
        self.bottom.setTabText(1, tr("Исключено (НПА и пр.)") + f" ({self.lst_excl.count()})")
        self.lst_struck.clear()
        for s in an.get("struck", []):
            self.lst_struck.addItem(f"{s['type']} {' '.join('№ ' + n for n in s.get('numbers', []))} {iso_to_ru(s.get('date', ''))} — {s.get('snippet', '')[:160]}")
        self.bottom.setTabText(2, tr("Из зачёркнутого текста") + f" ({self.lst_struck.count()})")
        self.lst_absent.clear()
        for d in self.mw.project.get("registry", []):
            if d["status"] == "absent":
                it = QListWidgetItem(f"{d['title']} — {d.get('summary', '')[:160]}")
                it.setData(Qt.UserRole, d["id"])
                self.lst_absent.addItem(it)
        self.bottom.setTabText(3, tr("Упомянуты как отсутствующие") + f" ({self.lst_absent.count()})")

    # ------------------------------------------------------------------ текст документа
    def _build_text(self, highlight_doc: str | None = None) -> None:
        an = self.mw.project.get("analysis", {})
        paras = an.get("paras", [])
        reg = self.mw.project.get("registry", [])
        marks: dict[int, list[tuple[int, int, str, bool]]] = {}
        for d in reg:
            for m in d.get("mentions", []):
                if m.get("in_list") or m.get("end", 0) <= m.get("start", 0):
                    continue
                marks.setdefault(m["para"], []).append((m["start"], m["end"], d["id"], d["id"] == highlight_doc))
        dark = is_dark()
        parts = []
        li, le = (an.get("list_para_range") or [-1, -1])
        for p in paras:
            from ...textnorm import prepare_text
            text = prepare_text(p["text"])
            ms = sorted(marks.get(p["idx"], []))
            out = []
            pos = 0
            for s, e, did, hot in ms:
                if s < pos:
                    continue
                out.append(html.escape(text[pos:s]))
                bg = ("#7a5b00" if dark else "#ffd54f") if hot else ("#3a4a6b" if dark else "#e3ebfb")
                out.append(f"<a name='m_{did}_{p['idx']}_{s}' href='doc:{did}' style='background:{bg};color:inherit;text-decoration:none'>{html.escape(text[s:e])}</a>")
                pos = e
            out.append(html.escape(text[pos:]))
            body = "".join(out).replace("\n", "<br/>")
            if p.get("struck"):
                body += f" <span style='color:#999;text-decoration:line-through'>{html.escape(p['struck'])}</span>"
            style = "margin:4px 0;"
            if p.get("heading"):
                style += "font-weight:600;margin-top:10px;"
            if li <= p["idx"] < le:
                style += "background:" + ("#2a3326" if dark else "#f3f8ee") + ";"
            if p.get("footnote"):
                style += "font-size:90%;color:#666;"
            parts.append(f"<p style='{style}'><a name='p_{p['idx']}'></a>{body}</p>")
        self.txt.setHtml("<div style='font-family:Times New Roman,serif;font-size:12pt'>" + "".join(parts) + "</div>")
        self._text_built = True

    def on_select(self) -> None:
        rows = sorted({i.row() for i in self.tbl.selectedItems()})
        if not rows:
            return
        did = self.tbl.item(rows[0], 0).data(Qt.UserRole)
        self.show_doc(did)

    def select_doc(self, did: str | None) -> None:
        if not did:
            return
        for r in range(self.tbl.rowCount()):
            if self.tbl.item(r, 0).data(Qt.UserRole) == did:
                self.tbl.selectRow(r)
                self.tbl.scrollToItem(self.tbl.item(r, 0))
                break
        self.show_doc(did)

    def show_doc(self, did: str) -> None:
        d = self.mw.doc(did)
        if not d:
            return
        self.cur_doc = did
        self.mention_idx = 0
        self._build_text(did)
        self.jump(0)
        det = []
        if d.get("numbers"):
            det.append(tr("Номера: ") + ", ".join(f"{n['num']}" + (" (вх.)" if n["kind"] == "in" else "") for n in d["numbers"]))
        if d.get("dates_seen") and len(set(d["dates_seen"])) > 1:
            det.append(tr("Даты в тексте: ") + ", ".join(iso_to_ru(x) for x in d["dates_seen"]))
        rels = []
        kinds = {"part_of": "к", "reply_to": "ответ на", "under": "во исполнение / по", "objection_to": "возражение на"}
        for r in d.get("relations", []):
            o = self.mw.doc(r["doc"])
            if o:
                rels.append(f"{kinds.get(r['kind'], r['kind'])} {o['title']}")
        if rels:
            det.append(tr("Связи: ") + "; ".join(rels))
        if d.get("summary"):
            det.append(tr("Кратко: ") + d["summary"][:300])
        self.lbl_detail.setText("\n".join(det))

    def jump(self, step: int) -> None:
        d = self.mw.doc(self.cur_doc) if self.cur_doc else None
        if not d:
            return
        ms = [m for m in d.get("mentions", []) if not m.get("in_list") and m.get("end", 0) > m.get("start", 0)]
        if not ms:
            an = self.mw.project.get("analysis", {})
            li = (an.get("list_para_range") or [-1])[0]
            if li >= 0:
                self.txt.scrollToAnchor(f"p_{li}")
            return
        self.mention_idx = (self.mention_idx + step) % len(ms)
        m = ms[self.mention_idx]
        self.txt.scrollToAnchor(f"m_{d['id']}_{m['para']}_{m['start']}")
        self.lbl_text.setText(tr("Текст документа") + f" — {tr('упоминание')} {self.mention_idx + 1} {tr('из')} {len(ms)}" +
                              (f" · {m.get('section', '')[:50]}" if m.get("section") else ""))

    def on_anchor(self, url) -> None:
        s = url.toString()
        if s.startswith("doc:"):
            self.select_doc(s[4:])

    # ------------------------------------------------------------------ действия
    def selected_ids(self) -> list[str]:
        if self.timeline.isVisible():
            it = self.timeline.currentItem()
            return [it.data(Qt.UserRole)] if it and it.data(Qt.UserRole) else []
        rows = sorted({i.row() for i in self.tbl.selectedItems()})
        return [self.tbl.item(r, 0).data(Qt.UserRole) for r in rows]

    def set_status(self, status: str) -> None:
        ids = self.selected_ids()
        if not ids:
            return
        self.mw.push_undo()
        for did in ids:
            d = self.mw.doc(did)
            if d:
                d["status"] = status
                if status == "confirmed" and d.get("flags", {}).get("merge_doubt"):
                    d["flags"]["merge_doubt"] = False
        from ... import project as P
        P.log_decision(self.mw.project, {"confirmed": "Подтверждено в реестре", "excluded": "Исключено из реестра", "proposed": "Возвращено"}[status],
                       "; ".join(self.mw.doc(i)["title"] for i in ids if self.mw.doc(i)))
        self.mw.after_decision()

    def edit(self) -> None:
        ids = self.selected_ids()
        if not ids:
            return
        from ..dialogs import DocEditDialog
        d = self.mw.doc(ids[0])
        dlg = DocEditDialog(self, d, self.mw.project)
        if dlg.exec():
            self.mw.push_undo()
            dlg.apply(d)
            from ... import project as P
            P.log_decision(self.mw.project, "Документ изменён", d["title"])
            self.mw.after_decision(rematch=True)

    def add_manual(self) -> None:
        from ..dialogs import DocEditDialog
        from ...analyzer import doc_title
        d = {"id": "", "type_id": "pismo", "type_name": "Письмо", "qualifier": "", "numbers": [], "date": "", "date_raw": "",
             "date_valid": True, "dates_seen": [], "in_date": "", "author": "", "addressee": "", "relations": [], "mentions": [],
             "list_items": [], "app_refs": [], "source": "manual", "status": "confirmed", "flags": {}, "summary": "",
             "summary_manual": False, "files": [], "alias": ""}
        dlg = DocEditDialog(self, d, self.mw.project, new=True)
        if dlg.exec():
            self.mw.push_undo()
            dlg.apply(d)
            ids = {x["id"] for x in self.mw.project["registry"]}
            n = len(ids) + 1
            while f"D{n:03d}" in ids:
                n += 1
            d["id"] = f"D{n:03d}"
            d["title"] = doc_title(d)
            self.mw.project["registry"].append(d)
            from ... import project as P
            P.log_decision(self.mw.project, "Документ добавлен вручную", d["title"])
            self.mw.after_decision(rematch=True)

    def context_menu(self, pos) -> None:
        m = QMenu(self)
        m.addAction(tr("Подтвердить"), lambda: self.set_status("confirmed"))
        m.addAction(tr("Исключить"), lambda: self.set_status("excluded"))
        m.addAction(tr("Вернуть"), lambda: self.set_status("proposed"))
        m.addAction(tr("Пометить как отсутствующий"), lambda: self.set_status("absent"))
        m.addSeparator()
        m.addAction(tr("Изменить…"), self.edit)
        m.addAction(tr("Слить выбранные в один документ"), self.merge_selected)
        m.addAction(tr("Показать в сопоставлении"), self.goto_matching)
        m.exec(self.tbl.viewport().mapToGlobal(pos))

    def merge_selected(self) -> None:
        ids = self.selected_ids()
        if len(ids) < 2:
            warn(self, "Слияние", "Выберите два или больше документов.")
            return
        from ...analyzer import doc_title
        self.mw.push_undo()
        reg = self.mw.project["registry"]
        main = self.mw.doc(ids[0])
        for did in ids[1:]:
            o = self.mw.doc(did)
            for n in o.get("numbers", []):
                if n not in main["numbers"]:
                    main["numbers"].append(n)
            main["mentions"].extend(o.get("mentions", []))
            main["list_items"] = sorted(set(main["list_items"]) | set(o.get("list_items", [])), key=lambda x: int(x) if str(x).isdigit() else 0)
            for it in self.mw.project.get("items", []):
                it["doc_ids"] = [ids[0] if x == did else x for x in it.get("doc_ids", [])]
                it["doc_ids"] = list(dict.fromkeys(it["doc_ids"]))
            reg.remove(o)
        main["title"] = doc_title(main)
        from ... import project as P
        P.log_decision(self.mw.project, "Документы слиты", main["title"])
        self.mw.after_decision(rematch=True)

    def goto_matching(self) -> None:
        ids = self.selected_ids()
        if ids:
            self.mw.go_step(3)
            self.mw.pages[3].select_doc(ids[0])

    def excl_menu(self, pos) -> None:
        it = self.lst_excl.itemAt(pos)
        if not it:
            return
        m = QMenu(self)
        m.addAction(tr("Вернуть в реестр"), lambda: self.restore_excluded(it.data(Qt.UserRole)))
        m.exec(self.lst_excl.viewport().mapToGlobal(pos))

    def restore_excluded(self, idx: int) -> None:
        from ...analyzer import doc_title
        an = self.mw.project.get("analysis", {})
        e = an.get("excluded", [])[idx]
        tid = next((t.id for t in doctypes.types() if t.name == e["type"]), "prochee")
        self.mw.push_undo()
        ids = {x["id"] for x in self.mw.project["registry"]}
        n = len(ids) + 1
        while f"D{n:03d}" in ids:
            n += 1
        d = {"id": f"D{n:03d}", "type_id": tid, "type_name": e["type"], "qualifier": "", "numbers": [{"num": x, "kind": "own"} for x in e.get("numbers", [])],
             "date": e.get("date", ""), "date_raw": "", "date_valid": True, "dates_seen": [], "in_date": "", "author": "", "addressee": "",
             "relations": [], "mentions": [{k: e[k] for k in ("para", "start", "end", "section", "snippet", "sentence", "text") if k in e}],
             "list_items": [], "app_refs": [], "source": "text", "status": "confirmed", "flags": {}, "summary": e.get("sentence", "")[:300],
             "summary_manual": False, "files": [], "alias": ""}
        d["title"] = doc_title(d)
        self.mw.project["registry"].append(d)
        del an["excluded"][idx]
        from ... import project as P
        P.log_decision(self.mw.project, "Возвращено из исключённых", d["title"])
        self.mw.after_decision(rematch=True)

    def export(self, kind: str) -> None:
        from pathlib import Path
        from ...exports import chronology_docx, chronology_xlsx
        start = str(Path(self.mw.project.get("output_dir") or "") / f"Хронология_документов.{kind}")
        p, _ = QFileDialog.getSaveFileName(self, tr("Экспорт хронологии"), start, f"*.{kind}")
        if not p:
            return
        try:
            (chronology_xlsx if kind == "xlsx" else chronology_docx)(self.mw.project, Path(p))
            self.mw.status(tr("Хронология сохранена: ") + p)
            from ..common import open_path
            open_path(p, select=True)
        except Exception as e:  # noqa: BLE001
            from ..common import friendly_error
            warn(self, "Экспорт", friendly_error(e))


def _ru_to_iso(s: str) -> str:
    m = re.match(r"^\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s*$", s or "")
    if not m:
        return ""
    return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
