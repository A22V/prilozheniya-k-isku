"""Имена папок и файлов (раздел 8.2)."""
from prilozh.listing import sanitize_component
from prilozh.naming import fit_length, render, unique

TPL = "{Пункт}-{Порядковый}_{Вид}_№{Номер}_от_{Дата}"


def test_template_full():
    v = {"Пункт": "05", "Порядковый": "1", "Вид": "Договор_займа", "Номер": "45-12/24", "Дата": "15.03.2024"}
    assert render(TPL, v) == "05-1_Договор_займа_№45-12-24_от_15.03.2024"


def test_template_skips_missing():
    v = {"Пункт": "15", "Порядковый": "1", "Вид": "Акт_осмотра", "Номер": "", "Дата": "19.11.2025"}
    assert render(TPL, v) == "15-1_Акт_осмотра_от_19.11.2025"
    v["Дата"] = ""
    assert render(TPL, v) == "15-1_Акт_осмотра"


def test_forbidden_and_reserved():
    assert sanitize_component('Письмо "ТОО «Альфа»" № 1/2: ответ?') == "Письмо_ТОО_Альфа_№_1-2_ответ"
    assert sanitize_component("CON") == "_CON"
    assert not sanitize_component("имя. ").endswith((".", " "))


def test_length_keeps_number_and_date():
    name = "05-1_" + "Очень_длинное_описание_" * 8 + "№45-12-24_от_15.03.2024"
    out = fit_length(name, ".pdf", 100, 300)
    assert len(out) + 4 <= 100 and out.endswith("№45-12-24_от_15.03.2024") and out.startswith("05-1_")


def test_duplicates():
    used = set()
    assert unique("a", ".pdf", used) == "a"
    assert unique("a", ".pdf", used) == "a_2"
    assert unique("a", ".pdf", used) == "a_3"


def test_translit():
    assert sanitize_component("Письмо Ответчика", do_translit=True) == "Pismo_Otvetchika"
