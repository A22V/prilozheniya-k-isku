"""Точка входа: окно программы; с параметрами --project/--main/--selftest — командная строка."""
import multiprocessing
import os
import sys


def _main() -> int:
    multiprocessing.freeze_support()
    args = sys.argv[1:]
    console = os.path.basename(sys.executable).lower().startswith("приложениякиску-консоль") or any(
        a in ("--project", "--main", "--selftest", "-h", "--help") for a in args)
    if "--gui-selftest" in args:
        return _gui_selftest()
    if console:
        from prilozh.cli import run
        return run(args)
    from prilozh.gui.app import main
    return main(sys.argv)


def _gui_selftest() -> int:
    """Проверка, что окно программы создаётся (все библиотеки Qt на месте). Код возврата 0 — успешно."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication

        from prilozh.gui.common import apply_theme
        from prilozh.gui.main_window import MainWindow
        app = QApplication(sys.argv[:1])
        apply_theme(app, "light", 10)
        w = MainWindow(app)
        w.show()
        for i in range(6):
            w.go_step(i)
            app.processEvents()
        w.dirty = False
        w.close()
        return 0
    except Exception:  # noqa: BLE001
        import traceback
        from prilozh.paths import logs_dir
        (logs_dir() / "gui_selftest.log").write_text(traceback.format_exc(), encoding="utf-8")
        return 3


if __name__ == "__main__":
    sys.exit(_main())
