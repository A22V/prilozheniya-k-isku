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
        return {"theme": "light", "font_size": 10, "lang": "ru", "recent": []}


def save_ui_settings(d: dict) -> None:
    p = settings_dir() / "interface.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


# --------------------------------------------------------------------------- цвета статусов (цвет + значок)

STATUS = {
    "green": ("✓", "#1b7f3b", "#e3f4e8", tr("готово")),
    "confirmed": ("✓", "#1b7f3b", "#e3f4e8", tr("подтверждено")),
    "yellow": ("?", "#8a6400", "#fff4d0", tr("проверить")),
    "red": ("!", "#b3261e", "#fde4e1", tr("проблема")),
    "none": ("!", "#b3261e", "#fde4e1", tr("файл не найден")),
    "excluded": ("—", "#6b6b6b", "#eeeeee", tr("исключено")),
    "absent": ("—", "#6b6b6b", "#eeeeee", tr("упомянут как отсутствующий")),
    "info": ("i", "#2e4e8f", "#e6ecf8", tr("информация")),
}
DARK_BG = {"green": "#1f3b2a", "confirmed": "#1f3b2a", "yellow": "#4a3f17", "red": "#4c2220", "none": "#4c2220",
           "excluded": "#333333", "absent": "#333333", "info": "#24324d"}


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
QMainWindow, QDialog { background: #f6f7f9; }
QWidget { font-size: %(fs)spt; }
QGroupBox { font-weight: 600; border: 1px solid #d5d9e0; border-radius: 6px; margin-top: 12px; padding-top: 6px; background: #ffffff; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #1f2a44; }
QPushButton { padding: 5px 12px; border: 1px solid #c3c9d4; border-radius: 5px; background: #ffffff; }
QPushButton:hover { background: #eef2fa; border-color: #8aa0cc; }
QPushButton:pressed { background: #dfe6f5; }
QPushButton:disabled { color: #9aa0aa; background: #f1f2f4; }
QPushButton#primary { background: #2f5bb7; color: white; border-color: #2a51a3; font-weight: 600; }
QPushButton#primary:hover { background: #3a68c9; }
QPushButton#danger { background: #ffffff; color: #b3261e; border-color: #e0a29d; }
QToolButton#step { border: none; border-bottom: 3px solid transparent; padding: 8px 14px; font-weight: 600; color: #47506a; background: transparent; }
QToolButton#step:checked { color: #2f5bb7; border-bottom: 3px solid #2f5bb7; }
QToolButton#step:hover { color: #2f5bb7; }
QFrame#stepbar { background: #ffffff; border-bottom: 1px solid #d5d9e0; }
QHeaderView::section { background: #eef1f6; padding: 4px; border: none; border-right: 1px solid #d5d9e0; border-bottom: 1px solid #d5d9e0; font-weight: 600; }
QTableWidget, QTreeWidget, QListWidget, QTextBrowser, QPlainTextEdit, QLineEdit, QComboBox, QSpinBox { background: #ffffff; border: 1px solid #d0d5de; border-radius: 4px; }
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected { background: #cfdcf6; color: #111; }
QLabel#hint { color: #5b6478; }
QLabel#big { font-size: %(fsb)spt; font-weight: 600; color: #1f2a44; }
QFrame#drop { border: 2px dashed #9fb0d4; border-radius: 8px; background: #f8faff; }
QProgressBar { border: 1px solid #c3c9d4; border-radius: 4px; text-align: center; background: #fff; height: 18px; }
QProgressBar::chunk { background: #2f5bb7; border-radius: 3px; }
QTabWidget::pane { border: 1px solid #d5d9e0; background: #fff; }
QTabBar::tab { padding: 5px 12px; }
"""

DARK_QSS = """
QMainWindow, QDialog { background: #1e2127; }
QWidget { font-size: %(fs)spt; color: #e3e6eb; }
QGroupBox { font-weight: 600; border: 1px solid #3a3f4a; border-radius: 6px; margin-top: 12px; padding-top: 6px; background: #252932; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #c9d4ee; }
QPushButton { padding: 5px 12px; border: 1px solid #4a5060; border-radius: 5px; background: #2c313b; }
QPushButton:hover { background: #343a46; border-color: #6c86c0; }
QPushButton:disabled { color: #6b7080; }
QPushButton#primary { background: #3d6ad0; color: white; border-color: #3560c0; font-weight: 600; }
QPushButton#danger { color: #ff8a80; border-color: #8a3b36; }
QToolButton#step { border: none; border-bottom: 3px solid transparent; padding: 8px 14px; font-weight: 600; color: #aab3c5; background: transparent; }
QToolButton#step:checked { color: #8fb0ff; border-bottom: 3px solid #8fb0ff; }
QFrame#stepbar { background: #252932; border-bottom: 1px solid #3a3f4a; }
QHeaderView::section { background: #2c313b; padding: 4px; border: none; border-right: 1px solid #3a3f4a; border-bottom: 1px solid #3a3f4a; font-weight: 600; color: #dfe4ee; }
QTableWidget, QTreeWidget, QListWidget, QTextBrowser, QPlainTextEdit, QLineEdit, QComboBox, QSpinBox { background: #22262e; border: 1px solid #3a3f4a; border-radius: 4px; color: #e3e6eb; }
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected { background: #34508a; color: #fff; }
QLabel#hint { color: #9aa3b5; }
QLabel#big { font-size: %(fsb)spt; font-weight: 600; color: #e7ecf7; }
QFrame#drop { border: 2px dashed #56679a; border-radius: 8px; background: #232833; }
QProgressBar { border: 1px solid #4a5060; border-radius: 4px; text-align: center; background: #22262e; }
QProgressBar::chunk { background: #3d6ad0; }
QTabWidget::pane { border: 1px solid #3a3f4a; background: #252932; }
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
    app.setStyleSheet(qss % {"fs": font_size, "fsb": font_size + 3})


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
