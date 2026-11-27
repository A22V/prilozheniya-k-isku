"""Запуск интерфейса."""
from __future__ import annotations

import logging
import logging.handlers
import sys

from .. import APP_NAME


def setup_logging() -> None:
    from ..paths import logs_dir
    log = logging.getLogger("prilozh")
    if log.handlers:
        return
    log.setLevel(logging.INFO)
    h = logging.handlers.RotatingFileHandler(logs_dir() / "журнал.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)


def main(argv=None) -> int:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from ..paths import clean_stale_temp, resource
    from .common import apply_theme, load_locale, ui_settings
    from .main_window import MainWindow
    setup_logging()
    clean_stale_temp()
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv or sys.argv)
    app.setApplicationName(APP_NAME)
    icon = resource("assets", "icon.ico")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    s = ui_settings()
    load_locale(s.get("lang", "ru"))
    apply_theme(app, s.get("theme", "light"), s.get("font_size", 10))
    sys.excepthook = _excepthook
    w = MainWindow(app)
    w.show()
    args = [a for a in (argv or sys.argv)[1:] if not a.startswith("-")]
    if args:
        from pathlib import Path
        p = Path(args[0])
        if p.suffix.lower() == ".json":
            w.open_project(p)
    return app.exec()


def _excepthook(tp, val, tb):
    import traceback
    logging.getLogger("prilozh").error("Необработанная ошибка: %s", "".join(traceback.format_exception(tp, val, tb)))
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        from .common import friendly_error
        if QApplication.instance():
            QMessageBox.warning(None, "Ошибка", friendly_error(val) + "\n\nПодробности записаны в журнал. Проект сохраняется автоматически.")
    except Exception:  # noqa: BLE001
        pass
