"""Набор эмодзи портала — тот же, что в клавиатуре эмодзи веб-интерфейса (web/scripts/emoji.mjs):
картинки в стиле iPhone и русские названия. Сервер проверяет по нему иконки и реакции,
ИИ помощник ищет в нём эмодзи по-русски."""

import json
import logging
import os
from functools import lru_cache
from pathlib import Path

from .settings import settings

log = logging.getLogger(__name__)


def _strip(s: str) -> str:
    return s.replace("\ufe0f", "")


@lru_cache(maxsize=1)
def catalog() -> list[dict]:
    """[{emoji, name, keywords, category}] по порядку клавиатуры. Пусто, если веб-интерфейс не собран."""
    path = Path(os.environ.get("EMOJI_DATA") or settings.web_dir / "emoji" / "data.json")
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        log.info("emoji set not found: %s", path)
        return []
    out = []
    for cat in data.get("categories", []):
        for eid in cat["emojis"]:
            e = data["emojis"].get(eid)
            if e:
                out.append({"emoji": e["skins"][0]["native"], "name": e["name"], "keywords": e.get("keywords", []),
                            "category": cat["id"], "skins": [s["native"] for s in e["skins"]]})
    return out


@lru_cache(maxsize=1)
def _known() -> frozenset[str]:
    return frozenset(_strip(s) for e in catalog() for s in e["skins"])


def known(value: str) -> bool:
    """Одно эмодзи из набора. Если набор не собран (разработка, тесты) — любое короткое значение."""
    value = (value or "").strip()
    if not catalog():
        return 0 < len(value) <= 16
    return _strip(value) in _known()


def search(query: str, limit: int = 20) -> list[dict]:
    """Поиск по русским названиям и словам. Если запрос — само эмодзи из набора, вернётся оно."""
    exact = _strip(query.strip())
    for e in catalog():
        if exact in (_strip(s) for s in e["skins"]):
            return [{"emoji": e["emoji"], "name": e["name"]}]
    words = query.casefold().replace("ё", "е").split()
    if not words:
        return []
    found = []
    for i, e in enumerate(catalog()):
        name = e["name"].casefold().replace("ё", "е")
        hay = " ".join([name, *e["keywords"]]).casefold().replace("ё", "е")
        if all(w in hay for w in words):
            # сначала точные совпадения названия, потом по порядку клавиатуры
            rank = 0 if name == query.casefold() else 1 if name.startswith(words[0]) else 2
            found.append((rank, i, {"emoji": e["emoji"], "name": e["name"]}))
    return [x[2] for x in sorted(found, key=lambda x: x[:2])[:limit]]
