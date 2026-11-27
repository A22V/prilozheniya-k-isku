"""Общие элементы интерфейса: темы, локализация, значки статусов, вспомогательные виджеты."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPalette
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)

from ..paths import resource, settings_dir

# --------------------------------------------------------------------------- локализация

_LOCALE: dict[str, str] = {}


def load_locale(lang: str) -> None:
    global _LOCALE
    _LOCALE = {}
    if lang and lang != "ru":
        p = resource("locale", f"{lang}.json")
        if p.exists():
            try:
                _LOCALE = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                _LOCALE = {}


def tr(text: str) -> str:
    """Перевод строки интерфейса (ключ — русский текст)."""
    return _LOCALE.get(text, text)


# --------------------------------------------------------------------------- настройки интерфейса

def ui_settings() -> dict:
    p = settings_dir() / "interface.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"theme": "light", "font_size": 11, "lang": "ru", "recent": []}


def save_ui_settings(d: dict) -> None:
    p = settings_dir() / "interface.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


# --------------------------------------------------------------------------- цвета статусов (цвет + значок)

STATUS = {
    "green": ("✓", "#0b6b2c", "#c9efd6", tr("готово")),
    "confirmed": ("✓", "#0b6b2c", "#c9efd6", tr("подтверждено")),
    "yellow": ("?", "#6b4a00", "#ffe08a", tr("проверить")),
    "red": ("!", "#a1150c", "#ffc9c4", tr("проблема")),
    "none": ("!", "#a1150c", "#ffc9c4", tr("файл не найден")),
    "excluded": ("—", "#4a4a4a", "#e2e2e2", tr("исключено")),
    "absent": ("—", "#4a4a4a", "#e2e2e2", tr("упомянут как отсутствующий")),
    "info": ("i", "#1a3a80", "#d6e2fb", tr("информация")),
}
DARK_BG = {"green": "#1d5a33", "confirmed": "#1d5a33", "yellow": "#6b5410", "red": "#7a231d", "none": "#7a231d",
           "excluded": "#3a3a3a", "absent": "#3a3a3a", "info": "#26407a"}


def status_of_doc(d: dict) -> str:
    if d.get("status") == "excluded":
        return "excluded"
    if d.get("status") == "absent":
        return "absent"
    files = d.get("files", [])
    if any(b.get("state") in ("confirmed", "manual") for b in files):
        reds = [w for w in d.get("match_warnings", []) if w.get("level") == "red" and w.get("code") not in ("no_file",)]
        return "red" if reds else "confirmed"
    if any(b.get("state") == "auto" for b in files):
        return "green"
    if any(b.get("state") == "proposed" for b in files):
        return "yellow"
    return "red"


def status_icon(st: str) -> str:
    return STATUS.get(st, STATUS["info"])[0]


def status_colors(st: str, dark: bool = False) -> tuple[QColor, QColor]:
    icon, fg, bg, _ = STATUS.get(st, STATUS["info"])
    if dark:
        return QColor("#e8e8e8"), QColor(DARK_BG.get(st, "#2a2a2a"))
    return QColor(fg), QColor(bg)


# --------------------------------------------------------------------------- тема

LIGHT_QSS = """
QMainWindow, QDialog { background: #eef1f6; }
QWidget { font-size: %(fs)spt; color: #0f1729; }
QToolTip { background: #0f1729; color: #ffffff; border: none; padding: 6px; }
QGroupBox { font-weight: 700; font-size: %(fsg)spt; color: #0b2a6b; border: 2px solid #b8c3d9; border-radius: 8px;
            margin-top: 16px; padding: 10px 8px 8px 8px; background: #ffffff; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 2px 10px; color: #ffffff; background: #1f4fb5; border-radius: 5px; }
QLabel { color: #0f1729; }
QLabel#hint { color: #34405a; }
QLabel#big { font-size: %(fsb)spt; font-weight: 800; color: #0b2a6b; }
QPushButton { padding: 7px 14px; border: 2px solid #6b7a99; border-radius: 6px; background: #ffffff; color: #0f1729; font-weight: 600; }
QPushButton:hover { background: #e3ebff; border-color: #1f4fb5; color: #0b2a6b; }
QPushButton:pressed { background: #c9d8ff; }
QPushButton:disabled { color: #9aa3b5; border-color: #ccd3e0; background: #f3f5f9; }
QPushButton#primary { background: #1f4fb5; color: #ffffff; border: 2px solid #163c8c; font-weight: 800; padding: 8px 18px; }
QPushButton#primary:hover { background: #2a62d8; }
QPushButton#primary:disabled { background: #9fb3df; border-color: #9fb3df; color: #eef2fb; }
QPushButton#go { background: #12813a; color: #ffffff; border: 2px solid #0c6a2e; font-weight: 800; padding: 9px 22px; font-size: %(fsg)spt; }
QPushButton#go:hover { background: #17994a; }
QPushButton#danger { background: #ffffff; color: #b3261e; border: 2px solid #c7473f; }
QPushButton#danger:hover { background: #fde4e1; }
QPushButton#reset { background: #ffffff; color: #b3261e; border: 2px solid #c7473f; font-weight: 800; padding: 9px 18px; }
QPushButton#reset:hover { background: #fde4e1; }
QToolButton { color: #0f1729; }
QToolButton#step { border: none; border-radius: 17px; padding: 7px 13px; margin: 6px 1px; font-weight: 700;
                   color: #1f2d4d; background: #e3e8f2; }
QToolButton#step:hover { background: #cfdaf5; color: #0b2a6b; }
QToolButton#step:checked { color: #ffffff; background: #1f4fb5; }
QToolButton#menu { font-weight: 700; padding: 7px 12px; border: 2px solid #6b7a99; border-radius: 6px; background: #ffffff; }
QToolButton#newproj { font-weight: 700; padding: 7px 12px; border: 2px solid #12813a; color: #0c6a2e; border-radius: 6px; background: #ffffff; }
QToolButton#newproj:hover { background: #e3f4e8; }
QFrame#stepbar { background: #ffffff; border-bottom: 3px solid #1f4fb5; }
QHeaderView::section { background: #d7dfee; color: #0b2a6b; padding: 6px 4px; border: none; border-right: 1px solid #b8c3d9;
                       border-bottom: 2px solid #8fa1c4; font-weight: 800; }
QTableWidget, QTreeWidget, QListWidget, QTextBrowser, QPlainTextEdit { background: #ffffff; border: 2px solid #b8c3d9; border-radius: 6px;
                       gridline-color: #d5dbe7; color: #0f1729; }
QLineEdit, QComboBox, QSpinBox { background: #ffffff; border: 2px solid #8fa1c4; border-radius: 5px; padding: 4px 6px; color: #0f1729; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: #1f4fb5; }
QComboBox QAbstractItemView { background: #ffffff; color: #0f1729; selection-background-color: #1f4fb5; selection-color: #ffffff; }
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected { background: #1f4fb5; color: #ffffff; }
QCheckBox, QRadioButton { color: #0f1729; spacing: 8px; }
QCheckBox::indicator, QRadioButton::indicator { width: 18px; height: 18px; }
QFrame#drop { border: 3px dashed #1f4fb5; border-radius: 10px; background: #f2f6ff; }
QFrame#drop QLabel { color: #0b2a6b; font-weight: 700; }
QProgressBar { border: 2px solid #8fa1c4; border-radius: 6px; text-align: center; background: #fff; height: 20px; color: #0f1729; font-weight: 700; }
QProgressBar::chunk { background: #12813a; border-radius: 4px; }
QTabWidget::pane { border: 2px solid #b8c3d9; background: #fff; border-radius: 4px; }
QTabBar::tab { padding: 7px 14px; font-weight: 700; color: #1f2d4d; background: #e3e8f2; border: 1px solid #b8c3d9; border-bottom: none;
               border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }
QTabBar::tab:selected { background: #1f4fb5; color: #ffffff; }
QStatusBar { background: #0b2a6b; color: #ffffff; font-weight: 600; }
QSplitter::handle { background: #c7d0e2; }
QSplitter::handle:horizontal { width: 4px; }
QSplitter::handle:vertical { height: 4px; }
"""

DARK_QSS = """
QMainWindow, QDialog { background: #12151b; }
QWidget { font-size: %(fs)spt; color: #f2f4f8; }
QToolTip { background: #f2f4f8; color: #12151b; border: none; padding: 6px; }
QGroupBox { font-weight: 700; font-size: %(fsg)spt; color: #ffffff; border: 2px solid #3f4a63; border-radius: 8px;
            margin-top: 16px; padding: 10px 8px 8px 8px; background: #1b2030; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 2px 10px; color: #ffffff; background: #3d6ad0; border-radius: 5px; }
QLabel#hint { color: #c3cbdb; }
QLabel#big { font-size: %(fsb)spt; font-weight: 800; color: #ffffff; }
QPushButton { padding: 7px 14px; border: 2px solid #7a88a8; border-radius: 6px; background: #252b3a; color: #ffffff; font-weight: 600; }
QPushButton:hover { background: #31394d; border-color: #8fb0ff; }
QPushButton:disabled { color: #6b7385; border-color: #3a4152; }
QPushButton#primary { background: #3d6ad0; color: white; border: 2px solid #5a85e8; font-weight: 800; padding: 8px 18px; }
QPushButton#go { background: #1f9a4b; color: white; border: 2px solid #2ab35b; font-weight: 800; padding: 9px 22px; font-size: %(fsg)spt; }
QPushButton#danger, QPushButton#reset { background: #252b3a; color: #ff8a80; border: 2px solid #d0574f; font-weight: 800; }
QToolButton#step { border: none; border-radius: 17px; padding: 7px 13px; margin: 6px 1px; font-weight: 700;
                   color: #dfe5f2; background: #262d3e; }
QToolButton#step:checked { color: #ffffff; background: #3d6ad0; }
QToolButton#menu, QToolButton#newproj { font-weight: 700; padding: 7px 12px; border: 2px solid #7a88a8; border-radius: 6px; background: #252b3a; }
QFrame#stepbar { background: #1b2030; border-bottom: 3px solid #3d6ad0; }
QHeaderView::section { background: #2a3247; padding: 6px 4px; border: none; border-right: 1px solid #3f4a63; border-bottom: 2px solid #5a6a90;
                       font-weight: 800; color: #ffffff; }
QTableWidget, QTreeWidget, QListWidget, QTextBrowser, QPlainTextEdit { background: #171b26; border: 2px solid #3f4a63; border-radius: 6px; color: #f2f4f8; }
QLineEdit, QComboBox, QSpinBox { background: #171b26; border: 2px solid #5a6a90; border-radius: 5px; padding: 4px 6px; color: #f2f4f8; }
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected { background: #3d6ad0; color: #fff; }
QFrame#drop { border: 3px dashed #5a85e8; border-radius: 10px; background: #1a2134; }
QFrame#drop QLabel { color: #ffffff; font-weight: 700; }
QProgressBar { border: 2px solid #5a6a90; border-radius: 6px; text-align: center; background: #171b26; font-weight: 700; }
QProgressBar::chunk { background: #1f9a4b; }
QTabWidget::pane { border: 2px solid #3f4a63; background: #1b2030; }
QTabBar::tab { padding: 7px 14px; font-weight: 700; background: #262d3e; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }
QTabBar::tab:selected { background: #3d6ad0; color: #fff; }
QStatusBar { background: #3d6ad0; color: #ffffff; font-weight: 600; }
"""


def apply_theme(app: QApplication, theme: str = "light", font_size: int = 10) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    if theme == "dark":
        pal.setColor(QPalette.Window, QColor("#1e2127"))
        pal.setColor(QPalette.WindowText, QColor("#e3e6eb"))
        pal.setColor(QPalette.Base, QColor("#22262e"))
        pal.setColor(QPalette.AlternateBase, QColor("#282c35"))
        pal.setColor(QPalette.Text, QColor("#e3e6eb"))
        pal.setColor(QPalette.Button, QColor("#2c313b"))
        pal.setColor(QPalette.ButtonText, QColor("#e3e6eb"))
        pal.setColor(QPalette.Highlight, QColor("#34508a"))
        pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
        pal.setColor(QPalette.ToolTipBase, QColor("#2c313b"))
        pal.setColor(QPalette.ToolTipText, QColor("#e3e6eb"))
        qss = DARK_QSS
    else:
        pal = app.style().standardPalette()
        pal.setColor(QPalette.AlternateBase, QColor("#f4f6fa"))
        qss = LIGHT_QSS
    app.setPalette(pal)
    f = QFont("Segoe UI" if sys.platform == "win32" else app.font().family())
    f.setPointSize(font_size)
    app.setFont(f)
    app.setStyleSheet(qss % {"fs": font_size, "fsb": font_size + 5, "fsg": font_size + 1})


def is_dark() -> bool:
    return ui_settings().get("theme") == "dark"


# --------------------------------------------------------------------------- мелочи

def hline() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.HLine)
    f.setStyleSheet("color: #d5d9e0;")
    return f


def hint(text: str) -> QLabel:
    lb = QLabel(text)
    lb.setObjectName("hint")
    lb.setWordWrap(True)
    return lb


def big(text: str) -> QLabel:
    lb = QLabel(text)
    lb.setObjectName("big")
    return lb


def button(text: str, tip: str = "", slot=None, primary: bool = False, danger: bool = False) -> QPushButton:
    b = QPushButton(tr(text))
    if tip:
        b.setToolTip(tr(tip))
    if primary:
        b.setObjectName("primary")
    if danger:
        b.setObjectName("danger")
    if slot:
        b.clicked.connect(slot)
    return b


def row(*widgets, stretch_last: bool = False, spacing: int = 6) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    for w in widgets:
        if w is None:
            lay.addStretch(1)
        elif isinstance(w, int):
            lay.addSpacing(w)
        elif hasattr(w, "setParent") and not hasattr(w, "addWidget"):
            lay.addWidget(w)
        else:
            lay.addLayout(w)
    if stretch_last:
        lay.addStretch(1)
    return lay


def col(*widgets, spacing: int = 6) -> QVBoxLayout:
    lay = QVBoxLayout()
    lay.setSpacing(spacing)
    for w in widgets:
        if w is None:
            lay.addStretch(1)
        elif isinstance(w, int):
            lay.addSpacing(w)
        elif hasattr(w, "addWidget") and not isinstance(w, QWidget):
            lay.addLayout(w)
        else:
            lay.addWidget(w)
    return lay


def open_path(path: str | Path, select: bool = False) -> None:
    """Открыть файл/папку в системной программе (выделив файл в проводнике)."""
    p = str(path)
    try:
        if sys.platform == "win32":
            if select and os.path.isfile(p):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
            else:
                os.startfile(p)  # noqa: S606
            return
    except OSError:
        pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(p))


def ask(parent, title: str, text: str, buttons=("Да", "Нет"), default: int = 0) -> int:
    box = QMessageBox(parent)
    box.setWindowTitle(tr(title))
    box.setText(tr(text))
    box.setIcon(QMessageBox.Question)
    btns = [box.addButton(tr(b), QMessageBox.AcceptRole if i == 0 else QMessageBox.RejectRole if i == len(buttons) - 1 else QMessageBox.ActionRole)
            for i, b in enumerate(buttons)]
    box.setDefaultButton(btns[default])
    box.exec()
    clicked = box.clickedButton()
    return btns.index(clicked) if clicked in btns else len(buttons) - 1


def info(parent, title: str, text: str) -> None:
    QMessageBox.information(parent, tr(title), tr(text))


def warn(parent, title: str, text: str) -> None:
    QMessageBox.warning(parent, tr(title), tr(text))


def friendly_error(e: BaseException) -> str:
    """Понятное сообщение без технической трассировки (трассировка — только в журнал)."""
    if isinstance(e, PermissionError):
        return f"Файл открыт другой программой или нет прав доступа: {getattr(e, 'filename', '')}\nЗакройте файл и нажмите «Повторить»."
    if isinstance(e, FileNotFoundError):
        return f"Файл или папка не найдены: {getattr(e, 'filename', '')}\nВозможно, отключён диск, флешка или сеть."
    if isinstance(e, OSError):
        if getattr(e, "errno", None) == 28:
            return "Нет места на диске."
        return f"Ошибка доступа к диску: {e.strerror or e}. Проверьте, подключены ли флешка/сетевой диск."
    return str(e) or type(e).__name__


class ElidedLabel(QLabel):
    def __init__(self, text: str = ""):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._full = text

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = text
        self.setToolTip(text)
        super().setText(text)


def tool(text: str, tip: str, slot=None) -> QToolButton:
    b = QToolButton()
    b.setText(text)
    b.setToolTip(tr(tip))
    b.setAutoRaise(True)
    if slot:
        b.clicked.connect(slot)
    return b


def card() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.StyledPanel)
    return f


def human_size(n: int | float | None) -> str:
    if not n:
        return "0"
    n = float(n)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit in ("Б", "КБ") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} ГБ"


__all__ = ["tr", "STATUS", "Qt"]
