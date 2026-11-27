"""Фоновые операции: окно никогда не «не отвечает»."""
from __future__ import annotations

import logging
import threading
import traceback

from PySide6.QtCore import QThread, Signal

from .common import friendly_error

log = logging.getLogger("prilozh")


class FuncWorker(QThread):
    """Выполнить функцию в фоне: fn(*args, progress=..., cancel=...) если она их принимает."""
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(object, str)

    def __init__(self, fn, *args, with_progress: bool = False, **kwargs):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.with_progress = with_progress
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()

    def run(self):
        try:
            if self.with_progress:
                res = self.fn(*self.args, progress=lambda a, b="": self.progress.emit(a, b),
                              cancel=self.cancel_event, **self.kwargs)
            else:
                res = self.fn(*self.args, **self.kwargs)
            self.done.emit(res)
        except Exception as e:  # noqa: BLE001
            log.error("Ошибка фоновой операции: %s\n%s", e, traceback.format_exc())
            self.failed.emit(friendly_error(e))

    def cancel(self):
        self.cancel_event.set()
        self.pause_event.clear()


class IndexWorker(QThread):
    stats = Signal(dict, str)
    done = Signal(dict, list)
    failed = Signal(str)

    big = Signal(str)

    def __init__(self, sources, main_doc, output_dir, extra, mode, parties, passwords, cache, existing=None, temp_root=None, workers=None,
                 skip_media=False, check_signatures=False):
        super().__init__()
        self.skip_media = skip_media
        self.check_signatures = check_signatures
        self.a = (sources, main_doc, output_dir, extra, mode, parties, passwords, cache, existing, temp_root, workers)
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()

    def run(self):
        from ..indexer import Cancelled, big_folder_warning, index_files, scan_sources
        sources, main_doc, output_dir, extra, mode, parties, passwords, cache, existing, temp_root, workers = self.a
        try:
            self.stats.emit({"total": 0, "done": 0, "ocr": 0, "errors": 0, "cached": 0, "start": 0}, "Поиск файлов…")
            files, skipped = scan_sources(sources, main_doc, output_dir, extra, log_cb=lambda m: log.info(m), skip_media=self.skip_media)
            bw = big_folder_warning(files)
            if bw:
                self.big.emit(bw)
            for s in skipped:
                log.info("Пропущено: %s — %s", s["path"], s["reason"])
            res = index_files(files, cache, mode=mode, parties=parties, passwords=passwords,
                              progress=lambda st, msg: self.stats.emit(st, msg), cancel=self.cancel_event,
                              pause=self.pause_event, temp_root=temp_root, existing=existing, workers=workers,
                              check_signatures=self.check_signatures)
            self.done.emit(res, skipped)
        except Cancelled:
            self.failed.emit("Индексация отменена")
        except Exception as e:  # noqa: BLE001
            log.error("Ошибка индексации: %s\n%s", e, traceback.format_exc())
            self.failed.emit(friendly_error(e))
