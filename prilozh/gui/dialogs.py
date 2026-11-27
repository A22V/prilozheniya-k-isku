"""Диалоги: изменения, поиск по всем файлам, настройки и словари, справка, правка документа, порядок, выбор файла."""
from __future__ import annotations

import os
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSpinBox,
                               QTextBrowser, QVBoxLayout)

from .. import config, doctypes
from ..dates import find_dates, iso_to_ru
from ..paths import resource
from .common import button, hint, open_path, tr


class TextDialog(QDialog):
    def __init__(self, parent, title: str, text: str):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(720, 520)
        lay = QVBoxLayout(self)
        t = QPlainTextEdit(text)
        t.setReadOnly(True)
        lay.addWidget(t)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class ChangesDialog(QDialog):
    """Отчёт об изменениях: новая редакция документа, пересканирование, перепривязка по хэшу."""

    def __init__(self, parent, report: dict, rescan: dict | None = None, relink: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Отчёт об изменениях"))
        self.resize(760, 520)
        lay = QVBoxLayout(self)
        parts = []
        if report.get("new"):
            parts.append("<h3>" + tr("Новые ссылки в документе") + "</h3><ul>" + "".join(f"<li>{x}</li>" for x in report["new"]) + "</ul>")
        if report.get("gone"):
            parts.append("<h3>" + tr("Исчезнувшие ссылки") + "</h3><ul>" + "".join(f"<li>{x}</li>" for x in report["gone"]) + "</ul>")
        if report.get("changed"):
            parts.append("<h3>" + tr("Изменившиеся реквизиты") + "</h3><ul>" + "".join(f"<li>{x}</li>" for x in report["changed"]) + "</ul>")
        if report.get("items_shift"):
            parts.append("<h3>" + tr("Изменения пунктов перечня") + "</h3><ul>" + "".join(f"<li>{x}</li>" for x in report["items_shift"]) + "</ul>")
        if rescan:
            if rescan.get("alerts"):
                parts.append("<h3 style='color:#b3261e'>" + tr("Требуют внимания") + "</h3><ul>" + "".join(f"<li>{a['text']}</li>" for a in rescan["alerts"]) + "</ul>")
            n_add, n_rem, n_ch = len(rescan.get("added", [])), len(rescan.get("removed", [])), len(rescan.get("changed", []))
            if n_add or n_rem or n_ch:
                parts.append(f"<p>{tr('Файлы')}: {tr('новых')} — {n_add}, {tr('удалённых')} — {n_rem}, {tr('изменённых')} — {n_ch}</p>")
        if relink and relink.get("relinked"):
            parts.append(f"<p>{tr('Перепривязано по содержимому (хэшу)')}: {relink['relinked']}</p>")
        if not parts:
            parts.append("<p>" + tr("Изменений нет.") + "</p>")
        parts.append("<p>" + tr("Решения по неизменившимся документам сохранены.") + "</p>")
        tb = QTextBrowser()
        tb.setHtml("".join(parts))
        lay.addWidget(tb)
        bb = QDialogButtonBox(QDialogButtonBox.Ok)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


class SearchDialog(QDialog):
    """Поиск по содержимому всех файлов папки (включая распознанный текст): номер, дата, слово."""

    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self.setWindowTitle(tr("Поиск по всем файлам"))
        self.resize(880, 560)
        lay = QVBoxLayout(self)
        r = QHBoxLayout()
        self.ed = QLineEdit()
        self.ed.setPlaceholderText(tr("Номер, дата или слово…"))
        self.ed.returnPressed.connect(self.search)
        r.addWidget(self.ed, 1)
        r.addWidget(button("Найти", "", self.search, primary=True))
        lay.addLayout(r)
        self.lst = QListWidget()
        self.lst.itemDoubleClicked.connect(self.open_item)
        lay.addWidget(self.lst, 1)
        lay.addWidget(hint(tr("Двойной щелчок — открыть файл в предпросмотре (шаг 4) с подсветкой найденного.")))

    def search(self):
        from .main_window import best_name
        q = self.ed.text().strip()
        if not q:
            return
        self.lst.clear()
        cache = self.mw.ensure_cache()
        ql = q.lower()
        alt = {ql}
        ds = find_dates(q)
        if ds and ds[0].iso:
            y, m, d = ds[0].iso.split("-")
            alt |= {f"{d}.{m}.{y}", f"{int(d)}.{m}.{y}", f"{d}.{m}.{y[2:]}"}
        n = 0
        # основной документ
        for p in self.mw.project.get("analysis", {}).get("paras", []):
            t = p["text"]
            if any(a in t.lower() for a in alt):
                it = QListWidgetItem(f"📄 {tr('Основной документ')}, абз. {p['idx'] + 1}: …{_around(t, alt)}…")
                self.lst.addItem(it)
                n += 1
        for h, rec in self.mw.project.get("files", {}).items():
            c = cache.get(h)
            if not c:
                continue
            for i, pg in enumerate(c["extract"].get("pages", [])):
                t = pg.get("text", "")
                if t and any(a in t.lower() for a in alt):
                    it = QListWidgetItem(f"{best_name(rec)}, {tr('стр.')} {i + 1}: …{_around(t, alt)}…")
                    it.setData(Qt.UserRole, (h, i))
                    self.lst.addItem(it)
                    n += 1
                    if n > 500:
                        break
        if n == 0:
            self.lst.addItem(tr("Ничего не найдено"))
        self.terms = [q]

    def open_item(self, it):
        data = it.data(Qt.UserRole)
        if not data:
            return
        h, page = data
        self.mw.go_step(3)
        mp = self.mw.pages[3]
        mp.show_file_in_preview(h, self.terms)
        mp.preview.go(page)
        self.accept()


def _around(t: str, alts: set[str]) -> str:
    low = t.lower()
    pos = min((low.find(a) for a in alts if a in low), default=0)
    return t[max(0, pos - 60):pos + 80].replace("\n", " ")


class HelpDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        from ..help_text import HELP_HTML
        self.setWindowTitle(tr("Справка"))
        self.resize(900, 700)
        lay = QVBoxLayout(self)
        tb = QTextBrowser()
        tb.setHtml(HELP_HTML)
        tb.setOpenExternalLinks(False)
        lay.addWidget(tb)
        r = QHBoxLayout()
        manual = resource("Инструкция_пользователя.pdf")
        if manual.exists():
            r.addWidget(button("Инструкция (PDF)", "", lambda: open_path(manual)))
        r.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        r.addWidget(bb)
        lay.addLayout(r)


class DocEditDialog(QDialog):
    """Правка документа реестра: вид, номер(а), дата, автор, адресат, краткое содержание."""

    def __init__(self, parent, d: dict, project: dict, new: bool = False):
        super().__init__(parent)
        self.setWindowTitle(tr("Новый документ") if new else tr("Документ реестра"))
        self.resize(640, 480)
        self.project = project
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.cmb_type = QComboBox()
        for t in doctypes.types():
            self.cmb_type.addItem(t.name, t.id)
        self.cmb_type.addItem(tr("Документ (прочее)"), "prochee")
        self.cmb_type.setCurrentIndex(max(0, self.cmb_type.findData(d.get("type_id"))))
        f.addRow(tr("Вид:"), self.cmb_type)
        self.ed_q = QLineEdit(d.get("qualifier", ""))
        self.ed_q.setPlaceholderText(tr("уточнение: «займа», «осмотра», «Устав ТОО «Альфа»»"))
        f.addRow(tr("Уточнение:"), self.ed_q)
        own = [n["num"] for n in d.get("numbers", []) if n["kind"] in ("own", "alt")]
        ins = [n["num"] for n in d.get("numbers", []) if n["kind"] == "in"]
        self.ed_num = QLineEdit(", ".join(own))
        f.addRow(tr("Номер(а):"), self.ed_num)
        self.ed_in = QLineEdit(", ".join(ins))
        f.addRow(tr("Входящий №:"), self.ed_in)
        self.ed_date = QLineEdit(iso_to_ru(d.get("date", "")))
        self.ed_date.setPlaceholderText("ДД.ММ.ГГГГ")
        f.addRow(tr("Дата:"), self.ed_date)
        roles = sorted({p.get("role", "") for p in project.get("parties", [])} | {"Истец", "Ответчик", "Третье лицо", "Прокурор", ""})
        self.cmb_auth = QComboBox()
        self.cmb_auth.setEditable(True)
        self.cmb_auth.addItems(roles)
        self.cmb_auth.setCurrentText(d.get("author", ""))
        f.addRow(tr("Автор:"), self.cmb_auth)
        self.cmb_addr = QComboBox()
        self.cmb_addr.setEditable(True)
        self.cmb_addr.addItems(roles)
        self.cmb_addr.setCurrentText(d.get("addressee", ""))
        f.addRow(tr("Адресат:"), self.cmb_addr)
        self.ed_sum = QPlainTextEdit(d.get("summary", ""))
        self.ed_sum.setMaximumHeight(110)
        f.addRow(tr("Краткое содержание (для хронологии):"), self.ed_sum)
        lay.addLayout(f)
        self.lbl_err = QLabel("")
        self.lbl_err.setStyleSheet("color:#b3261e")
        lay.addWidget(self.lbl_err)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.validate)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.orig_summary = d.get("summary", "")

    def validate(self):
        t = self.ed_date.text().strip()
        if t:
            ds = find_dates(t)
            if not ds or not ds[0].valid:
                self.lbl_err.setText(tr("Дата не распознана или невозможна. Формат: ДД.ММ.ГГГГ"))
                return
        self.accept()

    def apply(self, d: dict) -> None:
        from ..analyzer import doc_title
        tid = self.cmb_type.currentData()
        d["type_id"] = tid
        d["type_name"] = doctypes.by_id(tid).name if tid != "prochee" else tr("Документ")
        d["qualifier"] = self.ed_q.text().strip()
        nums = [{"num": x.strip(), "kind": "own"} for x in re.split(r"[,;]", self.ed_num.text()) if x.strip()]
        nums += [{"num": x.strip(), "kind": "in"} for x in re.split(r"[,;]", self.ed_in.text()) if x.strip()]
        d["numbers"] = nums
        ds = find_dates(self.ed_date.text().strip())
        d["date"] = ds[0].iso if ds else ""
        d["date_valid"] = True
        d["author"] = self.cmb_auth.currentText().strip()
        d["addressee"] = self.cmb_addr.currentText().strip()
        s = self.ed_sum.toPlainText().strip()
        if s != self.orig_summary:
            d["summary"] = s
            d["summary_manual"] = True
        flags = d.setdefault("flags", {})
        flags["no_requisites"] = not nums and not d["date"]
        d["manual_title"] = ""
        d["title"] = doc_title(d)


class OrderDialog(QDialog):
    """Порядок страниц/фото: перетаскивание или кнопки вверх/вниз."""

    def __init__(self, parent, items: list[tuple[str, str]], note: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr("Порядок страниц"))
        self.resize(560, 420)
        lay = QVBoxLayout(self)
        if note:
            lay.addWidget(hint(tr("Порядок определён: ") + note))
        self.lst = QListWidget()
        self.lst.setDragDropMode(QListWidget.InternalMove)
        for h, name in items:
            it = QListWidgetItem(name)
            it.setData(Qt.UserRole, h)
            self.lst.addItem(it)
        lay.addWidget(self.lst, 1)
        r = QHBoxLayout()
        r.addWidget(button("▲ выше", "", lambda: self.move(-1)))
        r.addWidget(button("▼ ниже", "", lambda: self.move(1)))
        r.addStretch(1)
        lay.addLayout(r)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def move(self, step):
        r = self.lst.currentRow()
        if r < 0 or not (0 <= r + step < self.lst.count()):
            return
        it = self.lst.takeItem(r)
        self.lst.insertItem(r + step, it)
        self.lst.setCurrentRow(r + step)

    def result_order(self) -> list[str]:
        return [self.lst.item(i).data(Qt.UserRole) for i in range(self.lst.count())]


class FilePickDialog(QDialog):
    """Выбор файла из проиндексированных (с фильтром)."""

    def __init__(self, parent, mw):
        super().__init__(parent)
        from .main_window import best_name
        self.mw = mw
        self.selected = None
        self.add_from_disk = False
        self.setWindowTitle(tr("Указать файл"))
        self.resize(760, 520)
        lay = QVBoxLayout(self)
        self.ed = QLineEdit()
        self.ed.setPlaceholderText(tr("Фильтр по имени, номеру, папке…"))
        self.ed.textChanged.connect(self.fill)
        lay.addWidget(self.ed)
        self.lst = QListWidget()
        self.lst.itemDoubleClicked.connect(self.choose)
        lay.addWidget(self.lst, 1)
        self.rows = []
        for h, r in mw.project.get("files", {}).items():
            if r.get("kind") in ("sig",):
                continue
            req = r.get("req") or {}
            desc = " ".join(x for x in [doctypes.by_id(req["type_id"]).name if req.get("type_id") else "",
                                        ("№ " + req["numbers"][0]) if req.get("numbers") else "",
                                        ("от " + iso_to_ru(req["date"])) if req.get("date") else ""] if x)
            self.rows.append((h, f"{best_name(r)}  —  {desc}  ({(r.get('rels') or [''])[0]})"))
            for k, seg in enumerate(r.get("segments", [])):
                sr = seg["req"]
                self.rows.append((f"{h}#{k}", f"   {best_name(r)} стр. {seg['pages'][0] + 1}–{seg['pages'][-1] + 1}  —  "
                                  f"{('№ ' + sr['numbers'][0]) if sr.get('numbers') else ''} {iso_to_ru(sr.get('date', ''))}"))
        self.fill()
        r = QHBoxLayout()
        b = QPushButton(tr("Файл с диска…"))
        b.clicked.connect(self.disk)
        r.addWidget(b)
        r.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(lambda: self.choose(self.lst.currentItem()))
        bb.rejected.connect(self.reject)
        r.addWidget(bb)
        lay.addLayout(r)

    def fill(self):
        q = self.ed.text().lower().strip()
        self.lst.clear()
        for h, t in self.rows:
            if q and q not in t.lower():
                continue
            it = QListWidgetItem(t)
            it.setData(Qt.UserRole, h)
            self.lst.addItem(it)

    def choose(self, it):
        if it:
            self.selected = it.data(Qt.UserRole)
            self.accept()

    def disk(self):
        self.add_from_disk = True
        self.reject()


class SettingsDialog(QDialog):
    """Настройки: пороги и режим «всё вручную», внешние программы, словари (открыть папку правок), язык."""

    def __init__(self, mw):
        super().__init__(mw)
        from .common import save_ui_settings, ui_settings
        self.mw = mw
        self.setWindowTitle(tr("Настройки и словари"))
        self.resize(720, 560)
        lay = QVBoxLayout(self)
        st = mw.project["settings"]
        th = config.load("matching")["thresholds"]
        f = QFormLayout()
        self.sp_green = QSpinBox()
        self.sp_green.setRange(50, 100)
        self.sp_green.setValue(int((st.get("thresholds") or {}).get("green", th["green"])))
        f.addRow(tr("Порог автопринятия (зелёный), %:"), self.sp_green)
        self.sp_yellow = QSpinBox()
        self.sp_yellow.setRange(20, 99)
        self.sp_yellow.setValue(int((st.get("thresholds") or {}).get("yellow", th["yellow"])))
        f.addRow(tr("Порог предложения (жёлтый), %:"), self.sp_yellow)
        self.cmb_manual = QComboBox()
        self.cmb_manual.addItem(tr("Автопринятие уверенных совпадений"), False)
        self.cmb_manual.addItem(tr("Всё вручную (автопринятие отключено)"), True)
        self.cmb_manual.setCurrentIndex(1 if st.get("manual_only") else 0)
        f.addRow(tr("Режим:"), self.cmb_manual)
        svc = config.load("service")
        ext = svc.get("external") or {}
        self.ed_cmp = QLineEdit((ext.get("pdf_compressor") or {}).get("path", ""))
        rb = QHBoxLayout()
        rb.addWidget(self.ed_cmp, 1)
        rb.addWidget(button("…", "", lambda: self._pick(self.ed_cmp)))
        f.addRow(tr("Внешний сжиматель PDF («Сжатие PDF»):"), rb)
        self.cmb_use_ext = QComboBox()
        self.cmb_use_ext.addItem(tr("Встроенное сжатие"), False)
        self.cmb_use_ext.addItem(tr("Внешняя программа"), True)
        self.cmb_use_ext.setCurrentIndex(1 if st.get("use_external_compressor") else 0)
        f.addRow(tr("Чем сжимать:"), self.cmb_use_ext)
        self.ed_anon = QLineEdit((ext.get("anonymizer") or {}).get("path", ""))
        ra = QHBoxLayout()
        ra.addWidget(self.ed_anon, 1)
        ra.addWidget(button("…", "", lambda: self._pick(self.ed_anon)))
        f.addRow(tr("Внешний обезличиватель (для режима ИИ):"), ra)
        self.cmb_lang = QComboBox()
        for t, k in (("Русский", "ru"), ("Қазақша", "kk"), ("English", "en")):
            self.cmb_lang.addItem(t, k)
        self.cmb_lang.setCurrentIndex(max(0, self.cmb_lang.findData(ui_settings().get("lang", "ru"))))
        f.addRow(tr("Язык интерфейса (после перезапуска):"), self.cmb_lang)
        self.cmb_conf = QComboBox()
        self.cmb_conf.addItem(tr("Обычный"), False)
        self.cmb_conf.addItem(tr("Конфиденциальный — ИИ запрещён"), True)
        self.cmb_conf.setCurrentIndex(1 if st.get("ai_forbidden") else 0)
        f.addRow(tr("Проект:"), self.cmb_conf)
        lay.addLayout(f)
        lay.addWidget(hint(tr("Словари видов документов, синонимы, шаблоны пунктов, чек-листы, веса сопоставления, профили лимитов и стоп-слова — "
                              "файлы YAML. Стандартные лежат в папке config программы; свои правки кладите в settings/user_config "
                              "(тот же файл с вашими дополнениями) — при обновлении программы они не перезаписываются.")))
        r = QHBoxLayout()
        r.addWidget(button("Открыть папку стандартных словарей", "", lambda: open_path(resource("config"))))
        r.addWidget(button("Открыть папку моих правок", "", lambda: open_path(config.user_config_dir())))
        r.addWidget(button("Перечитать словари", "", self._reload))
        r.addStretch(1)
        lay.addLayout(r)
        lay.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._save_ui = save_ui_settings
        self._ui = ui_settings

    def _pick(self, ed):
        p, _ = QFileDialog.getOpenFileName(self, tr("Программа"), "", "*.exe;;*")
        if p:
            ed.setText(p)

    def _reload(self):
        config.reload()
        self.mw.status("Словари перечитаны — нажмите F5 для повторного анализа")

    def save(self):
        mw = self.mw
        mw.push_undo()
        st = mw.project["settings"]
        st["thresholds"] = {"green": self.sp_green.value(), "yellow": self.sp_yellow.value()}
        st["manual_only"] = self.cmb_manual.currentData()
        st["use_external_compressor"] = self.cmb_use_ext.currentData()
        st["ai_forbidden"] = self.cmb_conf.currentData()
        svc = config.load("service")
        user = {"external": {"pdf_compressor": {"path": self.ed_cmp.text().strip(), "args": (svc.get("external") or {}).get("pdf_compressor", {}).get("args", ["{in}", "{out}"])},
                             "anonymizer": {"path": self.ed_anon.text().strip(), "args": (svc.get("external") or {}).get("anonymizer", {}).get("args", ["{in}", "{out}"])}}}
        config.save_user("service", user)
        s = self._ui()
        s["lang"] = self.cmb_lang.currentData()
        self._save_ui(s)
        from .. import matcher
        matcher.match_all(mw.project)
        mw.mark_dirty()
        mw.refresh_all()
        self.accept()
