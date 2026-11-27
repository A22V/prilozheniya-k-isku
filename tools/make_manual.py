"""Инструкция пользователя (PDF) из встроенной справки. Запуск: python tools/make_manual.py <выход.pdf>"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from prilozh import VERSION  # noqa: E402
from prilozh.help_text import HELP_HTML  # noqa: E402
from prilozh.pdftools import html_to_pdf  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else "Инструкция_пользователя.pdf")
html = HELP_HTML.replace("<h1>Приложения к иску — справка</h1>",
                         f"<h1>Приложения к иску</h1><p>Инструкция пользователя · версия {VERSION}</p>"
                         "<h2>Установка и запуск</h2><ul><li>Распакуйте архив в любую папку или на флешку. Установка и права администратора не нужны.</li>"
                         "<li>Запустите <b>ПриложенияКИску.exe</b>. Настройки и временные файлы хранятся в подпапках программы "
                         "(settings, cache, temp); если папка только для чтения — в %LOCALAPPDATA%\\ПриложенияКИску.</li>"
                         "<li>Обновление — замена папки программы; папки settings и config/пользовательские правки сохраните.</li>"
                         "<li>Требования: Windows 10 или 11 (64 бит), от 8 ГБ ОЗУ, экран от 1366×768.</li></ul>")
html_to_pdf(html, out)
print(out)
