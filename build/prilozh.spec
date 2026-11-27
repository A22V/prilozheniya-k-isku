# -*- mode: python ; coding: utf-8 -*-
# Сборка портативной папки (onedir — быстрее старт и меньше ложных срабатываний антивируса, без UPX).
# Два исполняемых файла с общими библиотеками: окно и консоль (для тестов и пакетной обработки).
import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
datas = [
    (os.path.join(ROOT, "config"), "config"),
    (os.path.join(ROOT, "locale"), "locale"),
    (os.path.join(ROOT, "assets"), "assets"),
]
datas += collect_data_files("pymupdf")
datas += collect_data_files("extract_msg")
hidden = collect_submodules("prilozh") + ["win32com", "win32com.client", "pythoncom", "pywintypes", "pillow_heif",
                                          "py7zr", "pyzipper", "olefile", "xlrd", "striprtf.striprtf"]
excludes = ["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.Qt3DCore",
            "PySide6.Qt3DRender", "PySide6.QtQuick3D", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtMultimedia",
            "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf", "PySide6.QtBluetooth", "PySide6.QtPositioning", "PySide6.QtSensors",
            "PySide6.QtSerialPort", "PySide6.QtWebSockets", "PySide6.QtNetworkAuth", "matplotlib", "scipy", "pandas", "IPython",
            "pytest", "anthropic"]

a = Analysis([os.path.join(ROOT, "ПриложенияКИску.py")], pathex=[ROOT], datas=datas, hiddenimports=hidden,
             excludes=excludes, noarchive=False)
pyz = PYZ(a.pure)
exe_gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ПриложенияКИску", console=False, upx=False,
              icon=os.path.join(ROOT, "assets", "icon.ico"), version=os.path.join(SPECPATH, "version_info.txt"))
exe_cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ПриложенияКИску-консоль", console=True, upx=False,
              icon=os.path.join(ROOT, "assets", "icon.ico"), version=os.path.join(SPECPATH, "version_info.txt"))
coll = COLLECT(exe_gui, exe_cli, a.binaries, a.datas, strip=False, upx=False, name="ПриложенияКИску")
