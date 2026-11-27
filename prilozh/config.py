"""Загрузка внешних настроек из config/ (стандартные) и settings/user_config/ (правки пользователя)."""
from __future__ import annotations

import copy
import json
from functools import lru_cache
from pathlib import Path

import yaml

from .paths import resource, settings_dir


def user_config_dir() -> Path:
    d = settings_dir() / "user_config"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read(path: Path):
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return json.loads(text)
    return yaml.safe_load(text)


def _merge(base, extra):
    if isinstance(base, dict) and isinstance(extra, dict):
        out = dict(base)
        for k, v in extra.items():
            out[k] = _merge(base.get(k), v) if k in base else v
        return out
    return copy.deepcopy(extra)


@lru_cache(maxsize=None)
def load(name: str) -> dict:
    """Стандартный файл config/<name>.yaml + пользовательский settings/user_config/<name>.yaml."""
    std = _read(resource("config", f"{name}.yaml")) or {}
    user = _read(user_config_dir() / f"{name}.yaml") or {}
    if name == "doctypes" and user.get("types"):
        by_id = {t["id"]: t for t in std.get("types", [])}
        order = [t["id"] for t in std.get("types", [])]
        prepend = []
        for t in user["types"]:
            if t["id"] in by_id:
                by_id[t["id"]] = {**by_id[t["id"]], **t}
            else:
                by_id[t["id"]] = t
                prepend.append(t["id"])
        return {"types": [by_id[i] for i in prepend + order]}
    return _merge(std, user)


def save_user(name: str, data: dict) -> Path:
    path = user_config_dir() / f"{name}.yaml"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    tmp.replace(path)
    load.cache_clear()
    return path


def reload() -> None:
    load.cache_clear()
    from . import doctypes
    doctypes.reset()
