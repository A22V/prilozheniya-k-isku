"""Пути программы: папка программы, настройки, кэш, временные файлы, длинные пути Windows."""
from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path

from . import APP_DIR_NAME

IS_WIN = os.name == "nt"


def app_root() -> Path:
    """Папка программы (рядом с .exe в сборке, корень репозитория при разработке)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource(*parts: str) -> Path:
    """Файл из комплекта программы (config, assets, locale, tesseract): сначала рядом с .exe (редактируется
    без пересборки), затем внутри сборки."""
    p = app_root().joinpath(*parts)
    if p.exists():
        return p
    base = Path(getattr(sys, "_MEIPASS", app_root()))
    return base.joinpath(*parts)


_DATA_ROOT: Path | None = None
DATA_ROOT_WARNING: str = ""


def _writable(d: Path) -> bool:
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / f".probe_{uuid.uuid4().hex}"
        probe.write_bytes(b"1")
        probe.unlink()
        return True
    except OSError:
        return False


def data_root() -> Path:
    """Корень для settings/cache/temp: папка программы или %LOCALAPPDATA%\\ПриложенияКИску."""
    global _DATA_ROOT, DATA_ROOT_WARNING
    if _DATA_ROOT is not None:
        return _DATA_ROOT
    override = os.environ.get("PRILOZH_DATA")
    if override:
        _DATA_ROOT = Path(override)
        _DATA_ROOT.mkdir(parents=True, exist_ok=True)
        return _DATA_ROOT
    root = lpp(app_root(), 120)
    if _writable(root / "settings"):
        _DATA_ROOT = root
    else:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
        _DATA_ROOT = lpp(Path(base) / APP_DIR_NAME, 120)
        _DATA_ROOT.mkdir(parents=True, exist_ok=True)
        DATA_ROOT_WARNING = (
            "Папка программы доступна только для чтения. Настройки и временные файлы "
            f"сохраняются в {_DATA_ROOT}"
        )
    return _DATA_ROOT


def settings_dir() -> Path:
    d = data_root() / "settings"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir() -> Path:
    d = data_root() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def temp_dir() -> Path:
    d = data_root() / "temp"
    d.mkdir(parents=True, exist_ok=True)
    return d


def new_temp(prefix: str = "op") -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix + "_", dir=temp_dir()))


def logs_dir() -> Path:
    d = data_root() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def lp(path: str | os.PathLike, reserve: int = 0) -> str:
    """Путь для работы с файлом: на Windows длинные пути получают префикс \\\\?\\.
    reserve — сколько символов ещё добавится к пути (для папок, внутри которых будут создаваться файлы)."""
    s = os.fspath(path)
    if not IS_WIN:
        return s
    if s.startswith("\\\\?\\"):
        return s
    s = os.path.abspath(s)
    if len(s) + reserve < 240:
        return s
    if s.startswith("\\\\"):
        return "\\\\?\\UNC\\" + s[2:]
    return "\\\\?\\" + s


def lpp(path: str | os.PathLike, reserve: int = 0) -> Path:
    return Path(lp(path, reserve))


def disp(path: str | os.PathLike) -> str:
    """Путь для показа пользователю и для проводника — без служебного префикса \\\\?\\."""
    s = os.fspath(path)
    if s.startswith("\\\\?\\UNC\\"):
        return "\\\\" + s[8:]
    if s.startswith("\\\\?\\"):
        return s[4:]
    return s


def long_name(path: str) -> str:
    """Полное имя вместо короткого 8.3 («BAE2~1» → «Александр СПК»), как его видит пользователь."""
    if not IS_WIN or "~" not in path:
        return path
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetLongPathNameW(lp(path), buf, 32768)
        if n:
            return disp(buf.value)
    except Exception:  # noqa: BLE001
        pass
    return path


def is_inside(child: Path, parent: Path) -> bool:
    try:
        c = Path(os.path.abspath(disp(child)))
        p = Path(os.path.abspath(disp(parent)))
        if IS_WIN:
            return str(c).lower() == str(p).lower() or str(c).lower().startswith(str(p).lower().rstrip("\\") + "\\")
        return c == p or p in c.parents
    except Exception:
        return False


def clean_stale_temp() -> None:
    """Удаление временных файлов, оставшихся после сбоя (при запуске)."""
    import shutil
    d = data_root() / "temp"
    if not d.exists():
        return
    for item in d.iterdir():
        try:
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink()
        except OSError:
            pass
