"""Копии и другие редакции основного документа в папке материалов (их не прикладывают к нему же)."""
from __future__ import annotations

import re

WORD_RE = re.compile(r"[а-яёәғқңөұүһіa-z0-9]+")


def shingles(text: str, n: int = 5, limit: int = 6000) -> set[int]:
    words = WORD_RE.findall(text.lower())[:limit]
    return {hash(" ".join(words[i:i + n])) for i in range(max(0, len(words) - n + 1))}


def mark_main_copies(project: dict, cache, threshold: float = 0.45) -> list[str]:
    """Помечает файлы, текст которых в значительной части совпадает с основным документом.
    Такие файлы по умолчанию не прикладываются (юрист может снять пометку)."""
    paras = project.get("analysis", {}).get("paras", [])
    main_text = "\n".join(p.get("text", "") for p in paras)
    main = shingles(main_text)
    if len(main) < 50:
        return []
    found = []
    for h, rec in project.get("files", {}).items():
        if rec.get("kind") not in ("docx", "doc", "pdf", "rtf", "odt", "txt"):
            continue
        c = cache.get(h) if cache is not None else None
        if not c:
            continue
        text = "\n".join(pg.get("text", "") for pg in c["extract"].get("pages", []))
        sh = shingles(text)
        if len(sh) < 50:
            continue
        common = len(sh & main)
        score = max(common / len(sh), common / len(main))
        if score >= threshold:
            pct = round(score * 100)
            rec["main_copy"] = pct
            if not any(w.get("code") == "main_copy" for w in rec.get("warnings", [])):
                rec.setdefault("warnings", []).append({
                    "code": "main_copy", "level": "info",
                    "text": f"Копия или другая редакция основного документа (совпадение текста {pct}%) — не прикладывается"})
            if "never_user" not in rec:
                rec["never"] = True
            found.append(h)
    return found
