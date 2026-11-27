"""Главное окно: пошаговый мастер из шести шагов (вкладки сверху), проект, решения юриста, отмена/повтор,
автосохранение и восстановление после сбоя."""
from __future__ import annotations

import copy
import json
import logging
import os
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu,
                               QStackedWidget, QStatusBar, QToolButton, QVBoxLayout, QWidget)

from .. import APP_NAME, PROJECT_SUFFIX, VERSION, config, matcher
from .. import project as P
from ..indexer import Cache
from ..paths import DATA_ROOT_WARNING, data_root, is_inside, settings_dir
from .common import (apply_theme, ask, friendly_error, info, save_ui_settings, status_of_doc, tr, ui_settings, warn)

log = logging.getLogger("prilozh")

STEPS = ["1. Источники", "2. Анализ", "3. Реестр", "4. Сопоставление", "5. Перечень", "6. Сборка"]
STEP_TIPS = ["Основной документ, папки материалов, выходная папка", "Чтение и распознавание файлов", "Реестр документов и хронология",
             "Сопоставление документов и файлов", "Перечень приложений и настройки пакета", "Проверка предупреждений и сборка пакета"]
UNDO_KEYS = ("registry", "items", "rejected_pairs", "never_attach", "accepted_warnings", "parties", "related_hints")


class MainWindow(QMainWindow):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.project: dict = P.new_project()
        self.cache: Cache | None = None
        self.undo_stack: list[dict] = []
        self.redo_stack: list[dict] = []
        self.dirty = False
        self.workers: list = []
        self.analysis_running = False
        self.setWindowTitle(APP_NAME)
        self.resize(1360, 820)
        self.setMinimumSize(1000, 640)

        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        # полоса шагов
        bar = QFrame()
        bar.setObjectName("stepbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(8, 0, 8, 0)
        bl.setSpacing(2)
        self.step_buttons: list[QToolButton] = []
        grp = QButtonGroup(self)
        grp.setExclusive(True)
        for i, s in enumerate(STEPS):
            b = QToolButton()
            b.setObjectName("step")
            b.setText(tr(s))
            b.setCheckable(True)
            b.setToolTip(tr("Перейти к шагу (Ctrl+%d)") % (i + 1))
            b.clicked.connect(lambda _=False, k=i: self.go_step(k))
            grp.addButton(b)
            bl.addWidget(b)
            self.step_buttons.append(b)
        bl.addStretch(1)
        self.lbl_project = QLabel("")
        self.lbl_project.setObjectName("hint")
        self.lbl_project.hide()
        new_btn = QToolButton()
        new_btn.setObjectName("newproj")
        new_btn.setText("＋ " + tr("Новый проект"))
        new_btn.setToolTip(tr("Очистить всё и начать заново (текущий проект можно сохранить)"))
        new_btn.clicked.connect(self.new_project)
        bl.addWidget(new_btn)
        menu_btn = QToolButton()
        menu_btn.setObjectName("menu")
        menu_btn.setText("☰ " + tr("Меню"))
        menu_btn.setPopupMode(QToolButton.InstantPopup)
        menu_btn.setMenu(self._build_menu())
        menu_btn.setAutoRaise(True)
        bl.addWidget(menu_btn)
        lay.addWidget(bar)

        from .pages.analysis_page import AnalysisPage
        from .pages.build_page import BuildPage
        from .pages.list_page import ListPage
        from .pages.matching_page import MatchingPage
        from .pages.registry_page import RegistryPage
        from .pages.sources_page import SourcesPage
        self.stack = QStackedWidget()
        self.pages = [SourcesPage(self), AnalysisPage(self), RegistryPage(self), MatchingPage(self), ListPage(self), BuildPage(self)]
        for p in self.pages:
            self.stack.addWidget(p)
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())
        self.go_step(0)

        # горячие клавиши
        for seq, fn in ((QKeySequence.Open, self.open_project_dialog), (QKeySequence.Save, self.save_project),
                        (QKeySequence.Undo, self.undo), (QKeySequence.Redo, self.redo), ("Ctrl+Y", self.redo),
                        ("Ctrl+F", self.search_dialog), ("F5", self.rescan), ("F1", self.help)):
            QShortcut(QKeySequence(seq), self, activated=fn)
        for i in range(6):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, activated=lambda k=i: self.go_step(k))
        # автосохранение каждые 2 минуты и после решений
        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self.autosave)
        self.autosave_timer.start(120_000)
        self.decision_timer = QTimer(self)
        self.decision_timer.setSingleShot(True)
        self.decision_timer.timeout.connect(self.autosave)
        if DATA_ROOT_WARNING:
            QTimer.singleShot(500, lambda: warn(self, "Папка программы только для чтения", DATA_ROOT_WARNING))
        QTimer.singleShot(300, self.check_recovery)
        self.refresh_all()

    # ------------------------------------------------------------------ меню
    def _build_menu(self) -> QMenu:
        m = QMenu(self)
        def act(text, slot, sc=None):
            a = QAction(tr(text), self)
            if sc:
                a.setShortcut(QKeySequence(sc))
            a.triggered.connect(slot)
            m.addAction(a)
            return a
        act("Новый проект", self.new_project)
        act("Открыть проект…", self.open_project_dialog, "Ctrl+O")
        self.recent_menu = m.addMenu(tr("Недавние проекты"))
        self._fill_recent()
        act("Сохранить", self.save_project, "Ctrl+S")
        act("Сохранить как…", self.save_project_as)
        m.addSeparator()
        act("Отменить", self.undo, "Ctrl+Z")
        act("Повторить", self.redo, "Ctrl+Y")
        act("Поиск по всем файлам…", self.search_dialog, "Ctrl+F")
        act("Пересканировать папки", self.rescan, "F5")
        m.addSeparator()
        act("Сохранить настройки как шаблон проекта…", self.save_template)
        act("Применить шаблон проекта…", self.apply_template)
        act("Настройки и словари…", self.settings_dialog)
        theme = m.addMenu(tr("Оформление"))
        for name, key in (("Светлая тема", "light"), ("Тёмная тема", "dark")):
            a = QAction(tr(name), self)
            a.triggered.connect(lambda _=False, k=key: self.set_theme(k))
            theme.addAction(a)
        for name, d in (("Шрифт крупнее", 1), ("Шрифт мельче", -1)):
            a = QAction(tr(name), self)
            a.triggered.connect(lambda _=False, k=d: self.font_step(k))
            theme.addAction(a)
        m.addSeparator()
        act("Очистить кэш распознавания", self.clear_cache)
        act("Удалить служебные данные проекта…", self.delete_service_data)
        act("Открыть журнал работы", self.open_log)
        m.addSeparator()
        act("Справка", self.help, "F1")
        act("О программе", self.about)
        return m

    def _fill_recent(self):
        self.recent_menu.clear()
        for p in ui_settings().get("recent", [])[:10]:
            a = QAction(p, self)
            a.triggered.connect(lambda _=False, x=p: self.open_project(Path(x)))
            self.recent_menu.addAction(a)

    def _remember_recent(self, path: str):
        s = ui_settings()
        rec = [x for x in s.get("recent", []) if x != path]
        s["recent"] = [path] + rec[:9]
        save_ui_settings(s)
        self._fill_recent()

    # ------------------------------------------------------------------ шаги
    def go_step(self, k: int) -> None:
        self.stack.setCurrentIndex(k)
        self.step_buttons[k].setChecked(True)
        page = self.pages[k]
        if hasattr(page, "on_show"):
            page.on_show()

    def badge_counts(self) -> list[int]:
        reg = self.project.get("registry", [])
        n3 = sum(1 for d in reg if d.get("status") == "proposed" and d.get("flags", {}).get("merge_doubt"))
        n4 = sum(1 for d in reg if status_of_doc(d) in ("yellow", "red") and d.get("status") not in ("excluded", "absent"))
        n6 = 0
        try:
            from ..packager import all_warnings
            n6 = sum(1 for w in all_warnings(self.project) if w["level"] == "red" and not w["accepted"])
        except Exception:  # noqa: BLE001
            pass
        return [0, 0, n3, n4, 0, n6]

    def refresh_badges(self) -> None:
        counts = self.badge_counts()
        for b, s, c in zip(self.step_buttons, STEPS, counts):
            b.setText(tr(s) + (f"  ● {c}" if c else ""))
            tip = tr(STEP_TIPS[STEPS.index(s)])
            b.setToolTip(tip + ("\n" + tr("Требует решения: ") + str(c) if c else ""))
        name = self.project.get("name") or ""
        path = self.project.get("_path") or ""
        short = name if len(name) <= 40 else name[:38] + "…"
        self.lbl_project.setText(f"{short}{' •' if self.dirty else ''}")
        self.lbl_project.setToolTip(path)
        self.setWindowTitle(f"{name} — {APP_NAME}" if name else APP_NAME)

    def refresh_all(self) -> None:
        for p in self.pages:
            if hasattr(p, "refresh"):
                try:
                    p.refresh()
                except Exception:  # noqa: BLE001
                    log.error("Ошибка обновления страницы: %s", traceback.format_exc())
        self.refresh_badges()

    def refresh_current(self) -> None:
        p = self.pages[self.stack.currentIndex()]
        if hasattr(p, "refresh"):
            p.refresh()
        self.refresh_badges()

    def status(self, text: str, ms: int = 6000) -> None:
        self.statusBar().showMessage(tr(text), ms)

    # ------------------------------------------------------------------ проект
    def ensure_cache(self) -> Cache:
        path = self.project.get("_path")
        if not path:
            path = str(P.default_project_path(self.project)) if self.project.get("output_dir") else None
        if path:
            cdir = P.cache_dir_for(Path(path))
        else:
            cdir = data_root() / "cache" / "без_проекта"
        if self.cache is None or Path(self.cache.root) != cdir:
            self.cache = Cache(cdir)
        self.project["_cache"] = self.cache
        return self.cache

    def new_project(self) -> None:
        if self.analysis_running:
            warn(self, "Идёт обработка", "Дождитесь окончания анализа или нажмите «Отмена» на шаге 2.")
            return
        if not self.dirty and (self.project.get("main_doc") or self.project.get("sources")):
            if ask(self, "Начать заново", "Очистить окно и начать новый проект?\nТекущий проект сохранён и его можно открыть через Меню → «Недавние проекты».",
                   ("Начать заново", "Отмена"), default=1) != 0:
                return
        if not self.confirm_discard():
            return
        self.project = P.new_project()
        self.cache = None
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.dirty = False
        self.refresh_all()
        self.go_step(0)

    def confirm_discard(self) -> bool:
        if not self.dirty:
            return True
        r = ask(self, "Несохранённые изменения", "Сохранить изменения текущего проекта?", ("Сохранить", "Не сохранять", "Отмена"))
        if r == 0:
            return self.save_project()
        return r == 1

    def open_project_dialog(self) -> None:
        if not self.confirm_discard():
            return
        p, _ = QFileDialog.getOpenFileName(self, tr("Открыть проект"), "", tr("Проект «Приложения к иску»") + f" (*{PROJECT_SUFFIX} *.json)")
        if p:
            self.open_project(Path(p))

    def open_project(self, path: Path) -> None:
        try:
            proj = P.load(path)
        except Exception as e:  # noqa: BLE001
            warn(self, "Проект не открыт", friendly_error(e))
            return
        self.project = proj
        if os.path.normcase(os.path.dirname(str(path))) != os.path.normcase(os.path.abspath(proj.get("output_dir") or "")):
            proj["_path_custom"] = True
        self.cache = None
        self.ensure_cache()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.dirty = False
        self._remember_recent(str(path))
        self._mark_session(str(path))
        missing = P.missing_paths(proj)
        self.refresh_all()
        if missing:
            self.relocate_dialog(missing)
        else:
            self.check_main_doc_changed()
            self.go_step(3 if proj.get("registry") else 0)
        self.status("Проект открыт")

    def save_project(self) -> bool:
        if not self.project.get("_path"):
            if not self.project.get("output_dir"):
                return self.save_project_as()
            self.project["_path"] = str(P.default_project_path(self.project))
        try:
            P.save(self.project)
        except Exception as e:  # noqa: BLE001
            warn(self, "Проект не сохранён", friendly_error(e) + "\n\n" + tr("Данные в программе не потеряны — проверьте диск и повторите."))
            return False
        self.dirty = False
        self._remember_recent(self.project["_path"])
        self._mark_session(self.project["_path"])
        self.refresh_badges()
        self.status("Проект сохранён")
        return True

    def save_project_as(self) -> bool:
        start = str(P.default_project_path(self.project)) if self.project.get("output_dir") else ""
        p, _ = QFileDialog.getSaveFileName(self, tr("Сохранить проект"), start, f"*{PROJECT_SUFFIX}")
        if not p:
            return False
        if not p.endswith(PROJECT_SUFFIX):
            p = p.removesuffix(".json") + PROJECT_SUFFIX
        self.project["_path"] = p
        self.project["_path_custom"] = True
        self.cache = None
        self.ensure_cache()
        return self.save_project()

    def autosave(self) -> None:
        if not self.dirty or self.analysis_running:
            return
        if self.project.get("_path") or self.project.get("output_dir"):
            try:
                if not self.project.get("_path"):
                    self.project["_path"] = str(P.default_project_path(self.project))
                P.save(self.project)
                self.dirty = False
                self.refresh_badges()
                self.status("Автосохранение выполнено", 2500)
            except Exception as e:  # noqa: BLE001
                self.status(tr("Автосохранение не удалось: ") + friendly_error(e), 8000)

    def mark_dirty(self) -> None:
        self.dirty = True
        self.decision_timer.start(1500)
        self.refresh_badges()

    # восстановление после сбоя
    def _session_file(self) -> Path:
        return settings_dir() / "session.json"

    def _mark_session(self, path: str, clean: bool = False) -> None:
        try:
            self._session_file().write_text(json.dumps({"project": path, "clean_exit": clean}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def check_recovery(self) -> None:
        try:
            s = json.loads(self._session_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if s.get("clean_exit") is False and s.get("project") and os.path.exists(s["project"]):
            if ask(self, "Восстановление", "Программа была закрыта аварийно. Открыть последнее автосохранение проекта?\n" + s["project"]) == 0:
                self.open_project(Path(s["project"]))

    def closeEvent(self, e):  # noqa: N802
        if self.analysis_running and ask(self, "Идёт обработка", "Идёт обработка файлов. Прервать и закрыть программу?") != 0:
            e.ignore()
            return
        if not self.confirm_discard():
            e.ignore()
            return
        for w in self.workers:
            if hasattr(w, "cancel_event"):
                w.cancel_event.set()
        self._mark_session(self.project.get("_path", ""), clean=True)
        e.accept()

    # ------------------------------------------------------------------ перенос, изменения
    def relocate_dialog(self, missing: list[str]) -> None:
        text = tr("Не найдены пути (сменилась буква флешки или проект перенесён):") + "\n" + "\n".join(missing[:8]) + "\n\n" + \
            tr("Укажите новое расположение папки материалов — файлы будут перепривязаны по содержимому (хэшу), а не по имени.")
        if ask(self, "Пути не найдены", text, ("Указать папку", "Позже")) != 0:
            return
        d = QFileDialog.getExistingDirectory(self, tr("Новое расположение папки материалов"))
        if not d:
            return
        old_sources = [s for s in self.project.get("sources", []) if not os.path.exists(s)]
        self.project["sources"] = [s for s in self.project.get("sources", []) if os.path.exists(s)] + [d]
        md = self.project.get("main_doc", {}).get("path")
        if md and not os.path.exists(md):
            cand = os.path.join(d, os.path.basename(md))
            if os.path.exists(cand):
                self.project["main_doc"]["path"] = cand
            else:
                p, _ = QFileDialog.getOpenFileName(self, tr("Где теперь основной документ?"), d)
                if p:
                    self.project["main_doc"]["path"] = p
        log.info("Перенос путей: %s → %s", old_sources, d)
        self.rescan(relink=True)

    def check_main_doc_changed(self) -> None:
        md = self.project.get("main_doc") or {}
        if not md.get("path") or not md.get("sha256") or not os.path.exists(md["path"]):
            return
        from ..indexer import full_sha256
        try:
            h = full_sha256(md["path"])
        except OSError:
            return
        if h != md["sha256"]:
            if ask(self, "Основной документ изменился", "Основной документ изменён (новая редакция). Выполнить повторный анализ и показать отчёт об изменениях?\nРешения по неизменившимся документам сохранятся.") == 0:
                self.start_analysis(reanalyze_only=True)

    # ------------------------------------------------------------------ отмена / повтор
    def snapshot(self) -> dict:
        snap = {k: copy.deepcopy(self.project.get(k)) for k in UNDO_KEYS}
        snap["_files_flags"] = {h: {k: r.get(k) for k in ("never", "do_not_modify", "order") if k in r}
                                for h, r in self.project.get("files", {}).items()}
        snap["_settings"] = copy.deepcopy(self.project.get("settings"))
        return snap

    def push_undo(self) -> None:
        self.undo_stack.append(self.snapshot())
        if len(self.undo_stack) > 100:
            self.undo_stack.pop(0)
        self.redo_stack.clear()

    def _restore(self, snap: dict) -> None:
        for k in UNDO_KEYS:
            self.project[k] = snap.get(k)
        self.project["settings"] = snap.get("_settings") or self.project["settings"]
        for h, r in self.project.get("files", {}).items():
            for k in ("never", "do_not_modify", "order"):
                r.pop(k, None)
            r.update(snap.get("_files_flags", {}).get(h, {}))

    def undo(self) -> None:
        if not self.undo_stack:
            self.status("Нечего отменять")
            return
        self.redo_stack.append(self.snapshot())
        self._restore(self.undo_stack.pop())
        self.mark_dirty()
        self.refresh_all()
        self.status("Действие отменено")

    def redo(self) -> None:
        if not self.redo_stack:
            self.status("Нечего повторять")
            return
        self.undo_stack.append(self.snapshot())
        self._restore(self.redo_stack.pop())
        self.mark_dirty()
        self.refresh_all()
        self.status("Действие повторено")

    # ------------------------------------------------------------------ анализ
    def validate_sources(self) -> str:
        pr = self.project
        if not (pr.get("main_doc") or {}).get("path"):
            return "Укажите основной документ (иск, отзыв, жалобу…)."
        if not pr.get("sources") and not pr.get("extra_files"):
            return "Добавьте хотя бы одну папку материалов или файлы."
        if not pr.get("output_dir"):
            return "Выберите выходную папку для пакета."
        for s in pr.get("sources", []):
            if is_inside(Path(pr["output_dir"]), Path(s)):
                return "Выходная папка не может совпадать с папкой материалов или находиться внутри неё — иначе пакет попадёт в следующее сканирование."
        return ""

    def start_analysis(self, reanalyze_only: bool = False) -> None:
        msg = self.validate_sources()
        if msg:
            warn(self, "Не всё указано", msg)
            return
        if self.analysis_running:
            return
        if not self.project.get("_path") or (not self.project.get("_path_custom") and
                                             os.path.normcase(os.path.dirname(self.project["_path"])) != os.path.normcase(os.path.abspath(self.project["output_dir"]))):
            # выходную папку сменили — проект, кэш и служебные файлы переезжают в новую
            self.project["_path"] = str(P.default_project_path(self.project))
            self.cache = None
        self.ensure_cache()
        self.analysis_running = True
        self.pages[1].start()
        self.go_step(1)
        from .workers import FuncWorker, IndexWorker
        self._pending = {"an": None, "idx": None, "skipped": [], "errors": []}
        md = self.project["main_doc"]["path"]
        aw = FuncWorker(self._analyze_main, md, self.project.get("parties"), self.project.get("doc_kind", "иск"))
        aw.done.connect(self._on_analysis_done)
        aw.failed.connect(lambda m: self._on_part_failed("анализ основного документа", m))
        self.workers.append(aw)
        aw.start()
        if reanalyze_only and self.project.get("files"):
            self._pending["idx"] = self.project["files"]
            self._pending["skipped"] = self.project.get("skipped", [])
            return
        cfg_workers = max(1, (os.cpu_count() or 2) - 1)
        iw = IndexWorker(self.project.get("sources", []), md, self.project["output_dir"], self.project.get("extra_files", []),
                         self.project["settings"].get("ocr_mode", "fast"), self.project.get("parties") or None,
                         self.project.get("passwords", []), self.cache, existing=self.project.get("files"),
                         temp_root=P.service_dir_for(Path(self.project["_path"])) / "распаковка", workers=cfg_workers,
                         skip_media=self.project["settings"].get("skip_media", False),
                         check_signatures=self.project["settings"].get("signature_check", False))
        iw.stats.connect(self.pages[1].on_stats)
        iw.big.connect(self.pages[1].on_big)
        iw.done.connect(self._on_index_done)
        iw.failed.connect(lambda m: self._on_part_failed("индексация папки", m))
        self.workers.append(iw)
        self.index_worker = iw
        iw.start()

    @staticmethod
    def _analyze_main(path: str, parties, kind):
        from ..analyzer import analyze
        from ..docreader import read_main_document
        from ..indexer import full_sha256
        doc = read_main_document(path)
        an = analyze(doc, parties or None, kind)
        return {"an": an, "sha256": full_sha256(path)}

    def _on_analysis_done(self, res) -> None:
        self._pending["an"] = res
        self.pages[1].on_main_done(res["an"])
        self._try_finish()

    def _on_index_done(self, files: dict, skipped: list) -> None:
        self._pending["idx"] = files
        self._pending["skipped"] = skipped
        self._try_finish()

    def _on_part_failed(self, what: str, msg: str) -> None:
        self._pending["errors"].append(f"{what}: {msg}")
        self.analysis_running = False
        self.pages[1].on_failed(f"{tr('Ошибка')} ({what}): {msg}")
        warn(self, "Ошибка", f"{what}: {msg}")

    def _try_finish(self) -> None:
        pend = self._pending
        if pend["an"] is None or pend["idx"] is None:
            return
        self.push_undo()
        an = pend["an"]["an"]
        had_registry = bool(self.project.get("registry"))
        old_files = self.project.get("files") or {}
        report = P.merge_analysis(self.project, an)
        self.project["main_doc"]["sha256"] = pend["an"]["sha256"]
        new_files = pend["idx"]
        rescan = P.rescan_diff(self.project, new_files) if old_files else {"alerts": []}
        relink = P.relink_files(self.project, new_files) if old_files else None
        self.project["files"] = new_files
        self.project["skipped"] = pend["skipped"]
        self.project.setdefault("rescan_alerts", [])
        self.project["rescan_alerts"] = rescan["alerts"]
        if not self.project.get("parties"):
            self.project["parties"] = an.parties
        if not an.list_found and self.project["settings"].get("list_mode") == "existing":
            self.project["settings"]["list_mode"] = "compose"
        for h, rec in new_files.items():
            o = old_files.get(h)
            if o and "never_user" in o:
                rec["never"] = o["never_user"]
                rec["never_user"] = o["never_user"]
        from ..similarity import mark_main_copies
        mark_main_copies(self.project, self.cache)
        matcher.match_all(self.project)
        if self.project["settings"].get("list_mode") == "compose" and not self.project.get("items"):
            from ..listing import compose_items
            self.project["items"] = compose_items(self.project, self.project["settings"].get("order", "mention"))
        P.log_decision(self.project, "Анализ", f"документов в реестре: {len(self.project['registry'])}, файлов: {len(new_files)}")
        self.analysis_running = False
        self.mark_dirty()
        self.autosave()
        self.refresh_all()
        self.pages[1].on_all_done()
        if had_registry and (report["new"] or report["gone"] or report["changed"] or report["items_shift"]):
            from .dialogs import ChangesDialog
            ChangesDialog(self, report, rescan).exec()
        elif rescan.get("alerts") or (relink and relink["relinked"]):
            from .dialogs import ChangesDialog
            ChangesDialog(self, {"new": [], "gone": [], "changed": [], "items_shift": []}, rescan, relink).exec()

    def rescan(self, relink: bool = False) -> None:
        if not self.project.get("main_doc"):
            return
        self.start_analysis()

    # ------------------------------------------------------------------ решения юриста
    def doc(self, doc_id: str) -> dict | None:
        return next((d for d in self.project.get("registry", []) if d["id"] == doc_id), None)

    def file_label(self, target: str) -> str:
        h = target.split("#")[0]
        rec = self.project["files"].get(h, {})
        name = best_name(rec)
        if "#" in target:
            seg = rec.get("segments", [])[int(target.split("#")[1])]
            pages = seg["pages"]
            name += f" (стр. {pages[0] + 1}–{pages[-1] + 1})" if len(pages) > 1 else f" (стр. {pages[0] + 1})"
        if rec.get("series"):
            name += f" + ещё {rec['series']['size'] - 1} фото"
        return name

    def confirm(self, doc_id: str, target: str | None = None) -> None:
        d = self.doc(doc_id)
        if not d:
            return
        self.push_undo()
        for b in d.get("files", []):
            if target is None or b["target"] == target:
                b["state"] = "confirmed"
        if d["status"] == "proposed":
            d["status"] = "confirmed"
        P.log_decision(self.project, "Подтверждено", f"{d['title']} → {', '.join(self.file_label(b['target']) for b in d.get('files', []))}")
        self.after_decision()

    def bind(self, doc_id: str, target: str, pages: list[int] | None = None, replace: bool = True) -> None:
        d = self.doc(doc_id)
        if not d:
            return
        self.push_undo()
        if replace and not d.get("flags", {}).get("no_requisites"):
            d["files"] = [b for b in d.get("files", []) if b.get("state") in ("confirmed", "manual") and b["target"] == target]
        d.setdefault("files", [])
        if not any(b["target"] == target for b in d["files"]):
            b = {"target": target, "state": "manual", "conf": None, "explain": ["привязано вручную"]}
            if pages:
                b["pages"] = pages
            d["files"].append(b)
        else:
            for b in d["files"]:
                if b["target"] == target:
                    b["state"] = "manual"
        if d["status"] == "proposed":
            d["status"] = "confirmed"
        # один файл → несколько пунктов: только с подтверждением
        others = [x for x in self.project["registry"] if x["id"] != doc_id and any(b["target"] == target and b.get("state") in ("confirmed", "manual") for b in x.get("files", []))]
        if others:
            if ask(self, "Файл уже привязан", f"Этот файл уже привязан к документу «{others[0]['title']}». Приложить его и к этому документу?\n(в пакете файл будет скопирован в обе папки)") != 0:
                self._restore(self.undo_stack.pop())
                return
        P.log_decision(self.project, "Привязано вручную", f"{d['title']} ← {self.file_label(target)}")
        self.after_decision()

    def unbind(self, doc_id: str, target: str) -> None:
        d = self.doc(doc_id)
        if not d:
            return
        self.push_undo()
        d["files"] = [b for b in d.get("files", []) if b["target"] != target]
        d["match"] = "red" if not d["files"] else d.get("match")
        P.log_decision(self.project, "Отвязано", f"{d['title']} — {self.file_label(target)}")
        self.after_decision()

    def reject(self, doc_id: str, target: str) -> None:
        """«Это не тот файл» — пара запоминается и больше не предлагается."""
        d = self.doc(doc_id)
        if not d:
            return
        self.push_undo()
        self.project.setdefault("rejected_pairs", []).append([doc_id, target])
        d["files"] = [b for b in d.get("files", []) if b["target"] != target]
        d["candidates"] = [c for c in d.get("candidates", []) if c["target"] != target]
        P.log_decision(self.project, "Не тот файл", f"{d['title']} — {self.file_label(target)}")
        self.after_decision(rematch=True)

    def accept_all_green(self) -> int:
        self.push_undo()
        n = 0
        for d in self.project.get("registry", []):
            for b in d.get("files", []):
                if b.get("state") == "auto":
                    b["state"] = "confirmed"
                    n += 1
                    if d["status"] == "proposed":
                        d["status"] = "confirmed"
        P.log_decision(self.project, "Приняты все зелёные", f"{n} привязок")
        self.after_decision()
        return n

    def set_status(self, doc_id: str, status: str) -> None:
        d = self.doc(doc_id)
        if not d:
            return
        self.push_undo()
        d["status"] = status
        P.log_decision(self.project, {"confirmed": "Документ подтверждён", "excluded": "Документ исключён", "proposed": "Документ возвращён"}.get(status, status), d["title"])
        self.after_decision()

    def set_never(self, h: str, value: bool = True) -> None:
        rec = self.project["files"].get(h)
        if not rec:
            return
        self.push_undo()
        rec["never"] = value
        rec["never_user"] = value
        if value:
            for d in self.project["registry"]:
                d["files"] = [b for b in d.get("files", []) if b["target"].split("#")[0] != h]
        P.log_decision(self.project, "Никогда не прикладывать" if value else "Снят запрет «не прикладывать»", rec["name"])
        self.after_decision(rematch=True)

    def add_doc_from_file(self, h: str, item_number: str | None = None) -> str:
        """Непривязанный файл → новый документ реестра (и, по желанию, пункт перечня)."""
        from ..analyzer import doc_title
        from .. import doctypes
        rec = self.project["files"][h]
        req = rec.get("req") or {}
        self.push_undo()
        ids = {d["id"] for d in self.project["registry"]}
        n = len(ids) + 1
        while f"D{n:03d}" in ids:
            n += 1
        tid = req.get("type_id") or "prochee"
        d = {"id": f"D{n:03d}", "type_id": tid, "type_name": doctypes.by_id(tid).name if tid != "prochee" else "Документ",
             "qualifier": "" if req.get("numbers") or req.get("date") else os.path.splitext(rec["name"])[0],
             "numbers": [{"num": x, "kind": "own"} for x in req.get("numbers", [])[:1]], "date": req.get("date", ""),
             "date_raw": "", "date_valid": True, "dates_seen": [], "in_date": req.get("in_date", ""), "author": req.get("author", ""),
             "addressee": "", "relations": [], "mentions": [], "list_items": [], "app_refs": [], "source": "folder",
             "status": "confirmed", "flags": {} if (req.get("numbers") or req.get("date")) else {"no_requisites": True},
             "summary": "", "summary_manual": False, "files": [{"target": h, "state": "manual", "conf": None, "explain": ["добавлен из папки"]}],
             "alias": "", "match": "confirmed"}
        d["title"] = doc_title(d)
        self.project["registry"].append(d)
        if item_number is not None:
            from ..listing import item_text_for_docs
            items = self.project.setdefault("items", [])
            nums = [int(it["number"]) for it in items if str(it["number"]).isdigit()]
            num = str(max(nums) + 1 if nums else 1) if item_number == "" else item_number
            it = next((x for x in items if str(x["number"]) == num), None)
            if it is None:
                items.append({"number": num, "text": item_text_for_docs([d]), "doc_ids": [d["id"]], "source": "manual"})
            else:
                it["doc_ids"].append(d["id"])
            d["list_items"] = [num]
        P.log_decision(self.project, "Добавлен документ из папки", f"{d['title']} ← {rec['name']}")
        self.after_decision()
        return d["id"]

    def after_decision(self, rematch: bool = False) -> None:
        if rematch:
            matcher.match_all(self.project)
        self.mark_dirty()
        self.refresh_current()

    # ------------------------------------------------------------------ прочее
    def search_dialog(self) -> None:
        from .dialogs import SearchDialog
        SearchDialog(self).exec()

    def settings_dialog(self) -> None:
        from .dialogs import SettingsDialog
        SettingsDialog(self).exec()

    def save_template(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, tr("Шаблон проекта"), tr("Название шаблона (например, «Иск в СМЭС», «Отзыв», «Апелляция»):"))
        if not ok or not name.strip():
            return
        d = settings_dir() / "templates"
        d.mkdir(parents=True, exist_ok=True)
        data = {"settings": {k: v for k, v in self.project["settings"].items() if k not in ("aes_password",)},
                "doc_kind": self.project.get("doc_kind")}
        (d / f"{name.strip()}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        self.status("Шаблон сохранён")

    def apply_template(self) -> None:
        d = settings_dir() / "templates"
        d.mkdir(parents=True, exist_ok=True)
        p, _ = QFileDialog.getOpenFileName(self, tr("Шаблон проекта"), str(d), "*.json")
        if not p:
            return
        data = json.loads(Path(p).read_text(encoding="utf-8"))
        self.push_undo()
        self.project["settings"].update(data.get("settings", {}))
        if data.get("doc_kind"):
            self.project["doc_kind"] = data["doc_kind"]
        self.mark_dirty()
        self.refresh_all()
        self.status("Шаблон применён")

    def set_theme(self, theme: str) -> None:
        s = ui_settings()
        s["theme"] = theme
        save_ui_settings(s)
        apply_theme(self.app, theme, s.get("font_size", 11))
        self.refresh_all()

    def font_step(self, d: int) -> None:
        s = ui_settings()
        s["font_size"] = max(8, min(18, s.get("font_size", 11) + d))
        save_ui_settings(s)
        apply_theme(self.app, s.get("theme", "light"), s["font_size"])

    def clear_cache(self) -> None:
        if ask(self, "Очистить кэш", "Удалить кэш распознавания этого проекта? Файлы будут распознаны заново при следующем анализе.") == 0:
            self.ensure_cache().clear()
            self.status("Кэш очищен")

    def delete_service_data(self) -> None:
        path = self.project.get("_path")
        if not path:
            return
        if ask(self, "Удалить служебные данные", "Удалить кэш распознавания (содержит текст документов), временные файлы и резервные копии проекта?\nСам файл проекта и собранные пакеты не удаляются.") == 0:
            P.delete_service_data(Path(path))
            from ..paths import clean_stale_temp
            clean_stale_temp()
            self.cache = None
            self.status("Служебные данные удалены")

    def open_log(self) -> None:
        from ..paths import logs_dir
        from .common import open_path
        open_path(logs_dir())

    def help(self) -> None:
        from .dialogs import HelpDialog
        HelpDialog(self).exec()

    def about(self) -> None:
        from .. import BUILD_DATE
        from ..ocr import is_available_message
        info(self, "О программе", f"{APP_NAME}\nВерсия {VERSION}, сборка {BUILD_DATE}\n\n{is_available_message()}\n\n"
             "Работает офлайн. Исходные файлы не изменяются.\nСторонние компоненты и лицензии — в файле LICENSES.txt.")


def best_name(rec: dict) -> str:
    """Отображаемое имя файла: из нескольких путей-дубликатов — с «правильным» расширением и осмысленным именем."""
    paths = rec.get("paths") or []
    if not paths:
        return rec.get("name", "")
    kind = rec.get("kind", "")
    def score(p):
        n = os.path.basename(p)
        ext = os.path.splitext(n)[1].lower().lstrip(".")
        s = 0
        if ext == kind or (kind == "jpg" and ext in ("jpg", "jpeg")):
            s -= 10
        import re
        if re.match(r"^(?:скан|scan|img|dsc|документ\d|image|photo)[_\s-]*\d", n, re.I):
            s += 5
        s += sum(ch.isdigit() for ch in n) * 0.1
        return s
    return os.path.basename(min(paths, key=score))
