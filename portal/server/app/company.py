"""Настройки компании (portal/config/company.yaml, пример — company.example.yaml)."""

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .settings import settings


@dataclass(frozen=True)
class TopicSeed:
    title: str
    icon: str | None = None
    write: tuple[str, ...] = ()
    inbox: tuple[str, ...] = ()
    assistant: bool = False
    loud: bool = False


@dataclass(frozen=True)
class GroupSeed:
    key: str
    title: str
    level: int
    topics: tuple[TopicSeed, ...]


@dataclass(frozen=True)
class Assistant:
    name: str
    emoji: str


@dataclass(frozen=True)
class Company:
    name: str
    departments: dict[str, str]          # тег -> рабочий топик
    special_tags: tuple[str, ...]
    assistants: dict[int, Assistant]      # уровень -> помощник
    groups: tuple[GroupSeed, ...] = field(default_factory=tuple)

    def is_department(self, tag: str) -> bool:
        return tag in self.departments


def _load(path: Path) -> Company:
    if not path.exists():
        path = path.with_name("company.example.yaml")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Company(
        name=raw["company_name"],
        departments={d["tag"]: d.get("topic") or d["tag"] for d in raw.get("departments", [])},
        special_tags=tuple(raw.get("special_tags", [])),
        assistants={int(k.removeprefix("level")): Assistant(v["name"], v.get("emoji", ""))
                    for k, v in raw.get("assistants", {}).items()},
        groups=tuple(
            GroupSeed(
                key=g["key"], title=g["title"], level=int(g.get("level", 1)),
                topics=tuple(TopicSeed(
                    title=t["title"], icon=t.get("icon"), write=tuple(t.get("write", [])), inbox=tuple(t.get("inbox", [])),
                    assistant=bool(t.get("assistant")), loud=bool(t.get("loud")),
                ) for t in g.get("topics", [])),
            ) for g in raw.get("groups", [])
        ),
    )


company = _load(settings.company_config)
