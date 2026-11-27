"""Каждый вариант написания реквизитов из раздела 4.3 ТЗ и фильтры раздела 4.4."""
import pytest

from prilozh.dates import find_dates
from prilozh.refs import extract
from prilozh.textnorm import norm_number, numbers_fuzzy, prepare_text


def refs(text):
    return [r for r in extract(prepare_text(text)) if not r.npa]


def nums(text):
    return [[n["num"] for n in r.numbers if n["kind"] in ("own", "alt")] for r in refs(text)]


@pytest.mark.parametrize("text", ["письмо № 123 от 01.10.2025", "письмо N 123 от 01.10.2025", "письмо No 123 от 01.10.2025",
                                  "письмо No. 123 от 01.10.2025", "письмо №123 от 01.10.2025", "письмо номер 123 от 01.10.2025"])
def test_number_sign_variants(text):
    r = refs(text)
    assert len(r) == 1 and r[0].numbers[0]["num"] == "123" and r[0].date == "2025-10-01"


def test_number_without_sign():
    r = refs("перечислено по п/п 1267 от 05.04.2024")
    assert r[0].type_id == "platezhka" and r[0].numbers[0]["num"] == "1267"


@pytest.mark.parametrize("num", ["16-01-25/456", "12-05-25/789", "45-12/24", "07/03-ДГП", "EXP-0101/25", "2-11-25-01234", "Д-555//10-02", "02/25"])
def test_number_shapes(num):
    r = refs(f"письмо № {num} от 01.10.2025")
    assert r[0].numbers[0]["num"] == num


def test_double_number():
    r = refs("письмо № 312 (№ 10/2) от 01.02.2025")
    assert [n["num"] for n in r[0].numbers] == ["312", "10/2"]


@pytest.mark.parametrize("text,iso", [("01.10.2026", "2026-10-01"), ("1.10.2026", "2026-10-01"), ("01.10.26", "2026-10-01"),
                                      ("01/10/2026", "2026-10-01"), ("2026-10-01", "2026-10-01"), ("«01» октября 2026 г.", "2026-10-01"),
                                      ("1 октября 2026 года", "2026-10-01"), ("2026 жылғы 1 қазан", "2026-10-01"),
                                      ("01.10.2026 ж.", "2026-10-01"), ("15 мая 2024 г.", "2024-05-15")])
def test_dates(text, iso):
    ds = find_dates(text)
    assert ds and ds[0].iso == iso


def test_impossible_date():
    ds = find_dates("от 31.11.2025")
    assert ds and not ds[0].valid


def test_line_breaks_and_dashes():
    r = refs("письмо № 16-01-\n25/456 от 07.10.\n2025")
    assert r[0].numbers[0]["num"] == "16-01-25/456" and r[0].date == "2025-10-07"
    r = refs("письмо № 123 от 01.10.2025")
    assert r[0].numbers[0]["num"] == "123"
    assert norm_number("16–01–25/456") == norm_number("16-01-25/456")


def test_enumeration():
    assert nums("письма № 511 от 02.11.2025 и № 534 от 05.11.2025") == [["511"], ["534"]]
    assert nums("претензии № 701, № 708, … № 744") == [["701"], ["708"], ["744"]]
    assert nums("платежные поручения №№ 1, 2 и 3") == [["1"], ["2"], ["3"]]


def test_range_expanded():
    r = refs("ДС № 1–5 к Договору")
    ds = [x for x in r if x.type_id == "dop_soglashenie"]
    assert [x.numbers[0]["num"] for x in ds] == ["1", "2", "3", "4", "5"] and all(x.from_range for x in ds)
    r = refs("договоры № 21–25")
    assert len(r) == 5


def test_incoming_number():
    r = refs("исх. № 93 от 10.08.2025 (вх. № 15-18-25/265 от 12.08.2025)")
    assert len(r) == 1
    kinds = {n["kind"]: n["num"] for n in r[0].numbers}
    assert kinds == {"own": "93", "in": "15-18-25/265"} and r[0].in_date == "2025-08-12"


def test_incomplete_requisites():
    assert refs("письмом № 345 Ответчик сообщил")[0].numbers[0]["num"] == "345"
    r = refs("актом осмотра от 19.11.2025 установлено")
    assert r[0].type_id == "akt" and r[0].date == "2025-11-19" and not r[0].numbers


def test_alias_definition():
    r = refs("заключен Договор займа № 45-12/24 от 15.03.2024 г. (далее — Договор займа)")
    assert r[0].alias == "Договор займа"


def test_part_of_reference():
    r = refs("Приложение № 2 к Договору № 45 от 01.01.2024")
    assert r[0].type_id == "prilozhenie_dogovora" and ("part_of", 1) in r[0].relations


def test_clause_reference_not_document():
    assert refs("согласно пункту 8.1.2 Договора займа") == []
    assert refs("см. раздел III, подпункт 2.4 настоящего заявления") == []


def test_npa_filtered():
    all_refs = extract(prepare_text("Постановлением Правительства Республики Казахстан от 12.12.2012 № 1570"))
    assert all(r.npa for r in all_refs)
    all_refs = extract(prepare_text("нормативным постановлением Верховного Суда Республики Казахстан от 29.06.2017 № 6"))
    assert all(r.npa for r in all_refs)
    assert refs("Законом Республики Казахстан от 13 июля 1999 года № 416-I") == []
    assert refs("статьей 272 ГК РК") == []


def test_requisites_of_parties_ignored():
    assert refs("БИН 120340012345, ИИК KZ12345678901234567890, тел. 8 701 123 45 67, сумма 1 500 000 тенге") == []


def test_absent_document():
    r = refs("Акт ввода в эксплуатацию от 01.01.2026 не представлен.")
    assert r[0].absent


def test_app_ref():
    r = refs("претензия исх. № 701 от 10.10.2025 (приложение № 17 к иску)")
    assert len(r) == 1 and r[0].app_refs == [17]


def test_kazakh_order():
    r = refs("2026 жылғы 1 қазандағы № 123 хат")
    assert r[0].numbers[0]["num"] == "123" and r[0].date == "2026-10-01"


def test_number_after_date():
    r = refs("письмом от 01.10.2025 № 123 сообщено")
    assert r[0].numbers[0]["num"] == "123" and r[0].date == "2025-10-01"


def test_fuzzy_numbers():
    assert numbers_fuzzy("16-01-25/456", "16-01-25/456") == 0
    assert numbers_fuzzy("16-01-25/456", "160125/456") == 1
    assert numbers_fuzzy("45-12/24", "45-12/2А") == 1
    assert numbers_fuzzy("123", "124") == 2
    assert norm_number("А-12") == norm_number("A-12")
