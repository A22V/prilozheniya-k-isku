"""Стороны дела: распознавание в шапке документа и в тексте, определение автора и адресата ссылки."""
from __future__ import annotations

import re

from .textnorm import SENT_END_RE, KZ_LETTERS

W = r"A-Za-zА-Яа-яЁё" + KZ_LETTERS

ROLE_FORMS = {
    "Истец": ["истец", "истца", "истцу", "истцом", "истце", "истцы", "истцов"],
    "Ответчик": ["ответчик", "ответчика", "ответчику", "ответчиком", "ответчике", "ответчики", "ответчиков"],
    "Третье лицо": ["третье лицо", "третьего лица", "третьему лицу", "третьим лицом", "третьи лица"],
    "Заявитель": ["заявитель", "заявителя", "заявителю", "заявителем"],
    "Должник": ["должник", "должника", "должнику", "должником"],
    "Взыскатель": ["взыскатель", "взыскателя", "взыскателю", "взыскателем"],
    "Кредитор": ["кредитор", "кредитора", "кредитору", "кредитором"],
    "Прокурор": ["прокурор", "прокурора", "прокурору", "прокурором", "прокуратура", "прокуратуры"],
    "Апеллянт": ["апеллянт", "апеллянта", "апеллянту", "апеллянтом"],
    "Талапкер": ["талапкер", "талапкердің", "талапкерге"],
    "Жауапкер": ["жауапкер", "жауапкердің", "жауапкерге"],
}
# синонимы сторон по договору — привязываются к роли пользователем или по «(далее — …)»
CONTRACT_ROLES = ["заемщик", "заёмщик", "займодатель", "займодавец", "подрядчик", "заказчик", "поставщик", "покупатель",
                  "арендатор", "арендодатель", "исполнитель", "продавец", "залогодатель", "залогодержатель",
                  "поручитель", "гарант", "бенефициар", "общество", "банк", "товарищество", "компания", "акимат",
                  "потребитель", "энергопередающая организация", "энергоснабжающая организация"]

HEADER_ROLE_RE = re.compile(
    r"^\s*(Истец|Истцы|Ответчик|Ответчики|Третье\s+лицо|Третьи\s+лица|Заявитель|Взыскатель|Должник|Кредитор|"
    r"Апеллянт|Податель\s+жалобы|Прокурор|Талапкер|Жауапкер|Представитель\s+\w+)"
    r"(?:\s*\([^)]{0,160}\))?\s*[:：\-–—]?\s*(?P<rest>.*)$", re.IGNORECASE | re.DOTALL)
ORG_RE = re.compile(r"(?:ТОО|АО|ИП|ГУ|РГП|ГКП|КГП|ЧУ|ОЮЛ|ПК|ОО|ЖШС|АҚ|LLP|JSC|LLC|Филиал\s+\w+)\s*[«\"“]([^»\"”]{2,80})[»\"”]", re.IGNORECASE)
QUOTED_RE = re.compile(r"[«\"“]([^»\"”]{2,80})[»\"”]")


def _norm_role(r: str) -> str:
    r = re.sub(r"\s+", " ", r.strip().lower())
    if r.startswith("истц") or r.startswith("истец"):
        return "Истец"
    if r.startswith("ответчик"):
        return "Ответчик"
    if r.startswith("трет"):
        return "Третье лицо"
    if r.startswith("податель") or r.startswith("апеллянт"):
        return "Апеллянт"
    if r.startswith("представитель"):
        return ""
    return r[:1].upper() + r[1:]


def parties_from_header(paras: list[str], limit: int = 40) -> list[dict]:
    """«Истец: ТОО «Альфа», БИН …» → [{"role": "Истец", "name": "ТОО «Альфа»", "synonyms": ["Альфа"]}]."""
    out: list[dict] = []
    pending_role = None
    for raw in paras[:limit]:
        line = raw.strip()
        if not line:
            continue
        if re.match(r"^(?:исковое\s+заявление|отзыв|возражени|апелляционн|кассационн|заявление|ходатайство|жалоба)", line, re.I) and len(line) < 120:
            break
        m = HEADER_ROLE_RE.match(line)
        if m:
            role = _norm_role(m.group(1))
            rest = m.group("rest").strip()
            if not role:
                pending_role = None
                continue
            if rest:
                _add_party(out, role, rest)
                pending_role = None
            else:
                pending_role = role
            continue
        if pending_role:
            _add_party(out, pending_role, line)
            pending_role = None
    return out


def _add_party(out: list[dict], role: str, text: str) -> None:
    text = text.replace("\n", " ") if text.count("«") > text.split("\n")[0].count("»") else text
    text = re.sub(r"^\s*\([^)]*\)\s*[:：\-–—]?\s*", "", text)
    name = re.split(r",\s*(?:БИН|ИИН|БСН|ЖСН|адрес|юр|г\.|место|тел|e-?mail|в лице)|\s+БИН|\s+ИИН|\n", text, maxsplit=1, flags=re.I)[0].strip(" ,;")
    if not name:
        return
    if name.count("«") > name.count("»"):
        name += "»" * (name.count("«") - name.count("»"))
    syn = []
    m = re.search(r"«((?:[^«»]|«[^«»]*»)+)»", name)
    if m:
        syn.append(m.group(1).strip())
        inner = re.search(r"«([^«»]{3,60})»", m.group(1))
        if inner:
            syn.append(inner.group(1).strip())
    bin_m = re.search(r"(?:БИН|ИИН|БСН|ЖСН)\s*[:№]?\s*(\d{12})", text)
    party = {"role": role, "name": name[:150], "synonyms": syn, "bin": bin_m.group(1) if bin_m else ""}
    for p in out:
        if p["role"] == role and p["name"] == party["name"]:
            return
    out.append(party)


def default_parties() -> list[dict]:
    return [{"role": "Истец", "name": "", "synonyms": [], "bin": ""},
            {"role": "Ответчик", "name": "", "synonyms": [], "bin": ""}]


class PartyMatcher:
    """Поиск упоминаний сторон с падежом (им./род./дат./твор.)."""

    def __init__(self, parties: list[dict]):
        self.entries: list[tuple[re.Pattern, str, str]] = []   # (regex, role, case|None)
        roles_present = {p["role"] for p in parties}
        for role in set(ROLE_FORMS) | roles_present:
            forms = ROLE_FORMS.get(role, [role.lower()])
            for i, f in enumerate(forms):
                case = self._case_of(f, forms[0], i)
                self.entries.append((re.compile(r"(?<![" + W + r"])" + re.escape(f) + r"(?![" + W + r"])", re.IGNORECASE), role, case))
        for p in parties:
            for syn in [p.get("name", "")] + list(p.get("synonyms", [])):
                syn = (syn or "").strip()
                if len(syn) < 3:
                    continue
                core = QUOTED_RE.search(syn)
                key = core.group(1) if core else syn
                if key.lower() in ROLE_FORMS:
                    continue
                if key.lower() in CONTRACT_ROLES or (len(key.split()) == 1 and key[0].isupper() and len(key) > 4 and not core):
                    stem = key[:-1] if len(key) > 5 else key
                    pat = r"(?<![" + W + r"])" + re.escape(stem) + r"[" + W + r"]{0,3}(?![" + W + r"])"
                    self.entries.append((re.compile(pat), p["role"], None))
                else:
                    self.entries.append((re.compile(re.escape(key), re.IGNORECASE), p["role"], "org"))

    @staticmethod
    def _case_of(form: str, nom: str, idx: int) -> str:
        if idx == 0:
            return "nom"
        f = form.split()[-1]
        if f.endswith(("ом", "ем", "им")):
            return "ins"
        if f.endswith(("у", "ю")) or f.endswith("ге"):
            return "dat"
        if f.endswith(("е",)) and not f.endswith("ие"):
            return "loc"
        if f.endswith(("ы", "и")) and idx >= 4:
            return "plural"
        return "gen"

    def find(self, text: str) -> list[tuple[int, int, str, str | None]]:
        res = []
        for rx, role, case in self.entries:
            for m in rx.finditer(text):
                c = case
                if c is None:
                    w = m.group(0).lower()
                    c = "ins" if w.endswith(("ом", "ем")) else "dat" if w.endswith(("у", "ю")) else \
                        "gen" if w.endswith(("а", "я", "и", "ы")) else "nom"
                res.append((m.start(), m.end(), role, c))
        res.sort()
        # убрать пересечения (длиннее — лучше)
        out = []
        for r in res:
            if out and r[0] < out[-1][1]:
                if (r[1] - r[0]) > (out[-1][1] - out[-1][0]):
                    out[-1] = r
                continue
            out.append(r)
        return out


VERB_SEND = r"(?:направил\w*|направлен\w*|выставил\w*|предъявил\w*|уведомил\w*|сообщил\w*|выдал\w*|подписал\w*|составил\w*|предоставил\w*|представил\w*|обратил\w*|ответил\w*|получил\w*|перечислил\w*|оплатил\w*)"


VERB_REPORT = r"(?:признал\w*|сообщил\w*|отказал\w*|просил\w*|подтвердил\w*|уведомил\w*|направил\w*|ответил\w*|предложил\w*|потребовал\w*|обязал\w*|гарантировал\w*|согласил\w*|указал\w*|известил\w*)"


def author_addressee(text: str, ref_start: int, type_end: int, req_end: int, pm: PartyMatcher) -> tuple[str, str]:
    """Автор и адресат ссылки по контексту предложения."""
    author = addressee = ""
    # граница предложения
    ends = [m.end() for m in SENT_END_RE.finditer(text, 0, ref_start)]
    sent_start = max([0] + ends + [text.rfind("\n", 0, ref_start) + 1])
    m_end = SENT_END_RE.search(text[req_end:])
    sent_end = req_end + (m_end.start() if m_end else min(len(text) - req_end, 200))
    found = pm.find(text[sent_start:sent_end])
    found = [(s + sent_start, e + sent_start, role, case) for s, e, role, case in found]
    # 1) родительный падеж сразу после вида или после реквизитов: «письмо Ответчика», «письмо ТОО «Альфа»»
    for s, e, role, case in found:
        if type_end <= s <= type_end + 40 and case in ("gen", "org") and not re.search(r"\b(?:в\s+адрес|к|на|для)\s*$", text[type_end:s], re.I):
            author = role
            break
        if req_end <= s <= req_end + 25 and case in ("gen", "org") and not re.search(r"(?:в\s+адрес|адресованн\w*|к|для)\s*$", text[req_end:s], re.I):
            author = role
            break
    # 1б) «Письмом № 93 от … Ответчик признал задолженность» — подлежащее после ссылки
    prefix = re.sub(r"^\s*\d+[.)]\s*", "", text[sent_start:ref_start])
    if not author and len(prefix.split()) <= 3 and not re.search(r"\d", prefix):
        for s, e, role, case in found:
            if s < req_end:
                continue
            gap = re.sub(r"\([^)]*\)", " ", text[req_end:s])
            if len(gap.strip(" ,")) > 25:
                break
            if case in ("nom", "org", "plural") and re.match(r"\s*(?:\w+\s+)?" + VERB_REPORT, text[e:e + 40], re.I):
                author = role
            break
    # 2) «в адрес Ответчика», «адресованное Истцу»
    for s, e, role, case in found:
        before = text[max(sent_start, s - 25):s]
        if re.search(r"(?:в\s+адрес|адресованн\w*|направленн\w*|на\s+имя)\s*$", before, re.I) and s >= ref_start - 80:
            if role != author:
                addressee = role
                break
    # 3) «Истец направил Ответчику претензию»
    if not author:
        pre = [(s, e, role, case) for s, e, role, case in found if s < ref_start]
        for s, e, role, case in reversed(pre):
            between = text[e:ref_start]
            if case in ("nom", "org", "plural") and re.search(VERB_SEND, between, re.I) and len(between) < 120:
                if re.search(r"получил\w*", between, re.I):
                    addressee = addressee or role
                else:
                    author = role
                break
        if not addressee:
            for s, e, role, case in pre:
                if case == "dat" and role != author:
                    addressee = role
                    break
    # 4) «направленное Истцом», «полученное от Ответчика»
    if not author:
        for s, e, role, case in found:
            if s >= req_end and case == "ins" and re.search(r"(?:направленн|подписанн|составленн|выданн|подготовленн)\w*\s*$", text[req_end:s], re.I):
                author = role
                break
            if re.search(r"\bот\s*$", text[max(0, s - 6):s]) and s >= req_end:
                author = role
                break
    if author == addressee:
        addressee = ""
    return author, addressee
