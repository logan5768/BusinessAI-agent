"""Инструменты ИИ помощника. Не зависят от ИИ-движка: движок `api` вызывает их напрямую,
движок `subscription` — через MCP-сервер (bot/ai/mcp_server.py).

Всем: память отдела (data/assistant/memory/<отдел>.md) и чтение навыков (data/assistant/skills/*.md).
Второму уровню доступа ещё: топики обеих групп, чтение и поиск сообщений, список сотрудников,
черновики постов/опросов, запись навыков. В Telegram инструменты ничего НЕ отправляют:
черновик бот показывает автору запроса, отправка — по его кнопке.
"""

import json
import re
from dataclasses import dataclass
from typing import Callable

from . import db
from .config import DATA_DIR, GROUP_TITLES, GROUPS

ASSISTANT_DIR = DATA_DIR / "assistant"
MEMORY_DIR = ASSISTANT_DIR / "memory"
SKILLS_DIR = ASSISTANT_DIR / "skills"
MEMORY_LIMIT = 6000   # символов памяти на отдел
SKILL_LIMIT = 8000    # символов на навык


@dataclass(frozen=True)
class ToolContext:
    request: str        # id запроса — к нему привязываются черновики
    level2: bool        # второй уровень доступа
    dept: str           # отдел сотрудника — его память


class ToolError(Exception):
    pass


def norm(s: str) -> str:
    return " ".join(s.casefold().replace("ё", "е").split())


def group_id(name: str) -> int:
    key = norm(name or "")
    for k, v in GROUPS.items():
        if norm(k) == key or key in norm(k) or norm(GROUP_TITLES.get(v, "")) == key:
            return v
    raise ToolError(f"Нет группы «{name}». Есть: {', '.join(GROUPS)}")


def topic_id(chat_id: int, topic) -> int:
    """Топик по номеру или названию. 1 — «Общий» (General)."""
    if isinstance(topic, int) or (isinstance(topic, str) and topic.strip().isdigit()):
        return int(topic)
    key = norm(str(topic or ""))
    rows = [r for r in db.topics_of(chat_id) if r["title"]]
    if key in ("", "общий", "general", "главный") and not any(norm(r["title"]) == key for r in rows):
        return 1
    exact = [r for r in rows if norm(r["title"]) == key]
    found = exact or [r for r in rows if key in norm(r["title"])]
    if len(found) == 1:
        return found[0]["topic_id"]
    names = ", ".join(f"#{r['topic_id']} {r['title']}" for r in rows)
    if not found:
        raise ToolError(f"Нет топика «{topic}». Топики: {names}")
    raise ToolError(f"Несколько топиков подходят под «{topic}»: "
                    + ", ".join(f"#{r['topic_id']} {r['title']}" for r in found))


def topic_title(chat_id: int, tid: int) -> str:
    for r in db.topics_of(chat_id):
        if r["topic_id"] == tid and r["title"]:
            return r["title"]
    return "Общий" if tid == 1 else f"топик #{tid}"


def fmt(rows) -> str:
    if not rows:
        return "Сообщений не найдено."
    out = []
    for r in rows:
        head = f"[#{r['message_id']}"
        if r["reply_to"]:
            head += f", ответ на #{r['reply_to']}"
        head += f"] {r['date'][:16].replace('T', ' ')} {r['author']}"
        out.append(f"{head}: {r['text']}")
    return "\n".join(out)


# --- память отдела и навыки -------------------------------------------------------

def safe_name(name: str) -> str:
    """Имя файла только из букв, цифр, пробела, _ и - (никаких путей)."""
    clean = re.sub(r"[^\w \-]", "", name or "", flags=re.UNICODE).strip()[:60]
    if not clean:
        raise ToolError("Пустое или недопустимое имя.")
    return clean


def memory_file(dept: str):
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    return MEMORY_DIR / f"{safe_name(dept or 'Без отдела')}.md"


def memory_lines(dept: str) -> list[str]:
    f = memory_file(dept)
    return [l[2:] for l in f.read_text(encoding="utf-8").splitlines() if l.startswith("- ")] if f.exists() else []


def memory_text(dept: str) -> str:
    lines = memory_lines(dept)
    return "\n".join(f"{i}. {l}" for i, l in enumerate(lines, 1)) if lines else "(пока пусто)"


def _write_memory(dept: str, lines: list[str]) -> None:
    memory_file(dept).write_text("".join(f"- {l}\n" for l in lines), encoding="utf-8")


def remember(ctx: ToolContext, a: dict) -> str:
    note = " ".join((a.get("note") or "").split())
    if not note:
        raise ToolError("Пустая заметка.")
    lines = memory_lines(ctx.dept)
    if sum(len(l) for l in lines) + len(note) > MEMORY_LIMIT:
        raise ToolError("Память отдела заполнена — сначала удалите устаревшее через forget.")
    _write_memory(ctx.dept, lines + [note[:500]])
    return f"Запомнил в память отдела «{ctx.dept}» (№{len(lines) + 1})."


def forget(ctx: ToolContext, a: dict) -> str:
    lines = memory_lines(ctx.dept)
    n = int(a.get("number") or 0)
    if not 1 <= n <= len(lines):
        raise ToolError(f"Нет заметки №{n}. Память:\n{memory_text(ctx.dept)}")
    removed = lines.pop(n - 1)
    _write_memory(ctx.dept, lines)
    return f"Удалил: {removed}"


def skill_index() -> list[tuple[str, str]]:
    """(имя, описание) всех навыков. Описание — первая строка файла."""
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for f in sorted(SKILLS_DIR.glob("*.md")):
        first = f.read_text(encoding="utf-8").split("\n", 1)[0]
        out.append((f.stem, first.lstrip("# ").strip()))
    return out


def read_skill(ctx: ToolContext, a: dict) -> str:
    f = SKILLS_DIR / f"{safe_name(a.get('name', ''))}.md"
    if not f.exists():
        raise ToolError("Нет такого навыка. Есть: " + ", ".join(n for n, _ in skill_index()))
    return f.read_text(encoding="utf-8")


def save_skill(ctx: ToolContext, a: dict) -> str:
    name = safe_name(a.get("name", ""))
    desc = " ".join((a.get("description") or "").split())
    body = (a.get("content") or "").strip()
    if not desc or not body:
        raise ToolError("Нужны описание и текст навыка.")
    if len(body) > SKILL_LIMIT:
        raise ToolError(f"Навык длиннее {SKILL_LIMIT} символов — сократите.")
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    (SKILLS_DIR / f"{name}.md").write_text(f"# {desc}\n\n{body}\n", encoding="utf-8")
    return f"Навык «{name}» сохранён — теперь он доступен помощнику у всех сотрудников."


def delete_skill(ctx: ToolContext, a: dict) -> str:
    f = SKILLS_DIR / f"{safe_name(a.get('name', ''))}.md"
    if not f.exists():
        raise ToolError("Нет такого навыка.")
    f.unlink()
    return "Навык удалён."


# --- инструменты групп (второй уровень) ----------------------------------------------

def list_topics(ctx: ToolContext, a: dict) -> str:
    lines = []
    for name, cid in GROUPS.items():
        lines.append(f"Группа «{name}» ({GROUP_TITLES.get(cid, '')}):")
        ids = sorted({1} | {r["topic_id"] for r in db.topics_of(cid)})
        for t in ids:
            title = topic_title(cid, t)
            lines.append(f"  #{t} {'(название пока неизвестно)' if title.startswith('топик #') else title}"
                         + (" — общий топик группы" if t == 1 else ""))
    return "\n".join(lines)


def list_employees(ctx: ToolContext, a: dict) -> str:
    rows = db.list_users()
    if not rows:
        return "Сотрудники не зарегистрированы."
    return "\n".join(f"{r['full_name']} — {r['department']}" + (f" (@{r['username']})" if r["username"] else "")
                     for r in sorted(rows, key=lambda r: (r["department"], r["full_name"])))


def read_messages(ctx: ToolContext, a: dict) -> str:
    cid = group_id(a.get("group", ""))
    tid = topic_id(cid, a.get("topic"))
    limit = max(1, min(int(a.get("limit") or 50), 200))
    return f"{GROUP_TITLES.get(cid)} › {topic_title(cid, tid)}:\n" + fmt(db.recent_messages(cid, tid, limit))


def search_messages(ctx: ToolContext, a: dict) -> str:
    words = re.findall(r"\w+", a.get("query", ""))
    if not words:
        raise ToolError("Пустой запрос.")
    # грубое «основа слова»: для длинных слов отрезаем окончание и ищем по префиксу
    terms = [f'"{w[:-2] if len(w) > 5 else w}"*' for w in words]
    cids = [group_id(a["group"])] if a.get("group") else list(GROUPS.values())
    tid = topic_id(cids[0], a["topic"]) if a.get("topic") not in (None, "") and len(cids) == 1 else None
    limit = max(1, min(int(a.get("limit") or 30), 100))
    rows = db.search_messages(" OR ".join(terms), cids, tid, limit)
    out = []
    for r in rows:
        where = f"{GROUP_TITLES.get(r['chat_id'])} › {topic_title(r['chat_id'], r['thread_id'])}"
        out.append(f"{where} " + fmt([r]))
    return "\n".join(out) or "Ничего не найдено."


def _place(a: dict) -> tuple[int, int, str]:
    cid = group_id(a.get("group", ""))
    tid = topic_id(cid, a.get("topic"))
    return cid, tid, f"{GROUP_TITLES.get(cid)} › {topic_title(cid, tid)}"


def draft_post(ctx: ToolContext, a: dict) -> str:
    text = (a.get("text") or "").strip()
    if not text:
        raise ToolError("Пустой текст поста.")
    if len(text) > 4000:
        raise ToolError("Пост длиннее 4000 символов — сократите.")
    cid, tid, where = _place(a)
    did = db.add_draft(ctx.request, "post", cid, tid, json.dumps({"text": text}, ensure_ascii=False))
    return f"Черновик поста #{did} для «{where}» готов. Автор запроса увидит его и сам решит, отправлять ли."


def draft_poll(ctx: ToolContext, a: dict) -> str:
    q = (a.get("question") or "").strip()
    opts = [str(o).strip() for o in a.get("options") or [] if str(o).strip()]
    if not q or len(q) > 300:
        raise ToolError("Вопрос опроса: 1–300 символов.")
    if not 2 <= len(opts) <= 12 or any(len(o) > 100 for o in opts):
        raise ToolError("Нужно 2–12 вариантов ответа, каждый до 100 символов.")
    cid, tid, where = _place(a)
    body = {"question": q, "options": opts,
            "anonymous": bool(a.get("anonymous", False)), "multiple": bool(a.get("multiple", False))}
    did = db.add_draft(ctx.request, "poll", cid, tid, json.dumps(body, ensure_ascii=False))
    return f"Черновик опроса #{did} для «{where}» готов. Автор запроса увидит его и сам решит, отправлять ли."


# --- описание инструментов (JSON Schema) -------------------------------------------

Tool = tuple[Callable[[ToolContext, dict], str], str, dict]

GROUP_ARG = {"type": "string", "description": "Группа: " + ", ".join(GROUPS)}
TOPIC_ARG = {"type": "string", "description": "Топик: номер или название (1 — общий топик группы)"}

COMMON_TOOLS: dict[str, Tool] = {
    "remember": (remember, "Сохранить полезный факт в общую память отдела сотрудника "
                 "(видят все сотрудники этого отдела). Не сохраняй личное и секреты.",
                 {"type": "object", "required": ["note"], "properties": {"note": {"type": "string"}}}),
    "forget": (forget, "Удалить заметку из памяти отдела по номеру.",
               {"type": "object", "required": ["number"], "properties": {"number": {"type": "integer"}}}),
    "read_skill": (read_skill, "Прочитать навык (инструкцию) по имени из списка навыков.",
                   {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}}),
}

LEVEL2_TOOLS: dict[str, Tool] = {
    "save_skill": (save_skill, "Создать или обновить общий навык помощника (инструкцию для всех сотрудников). "
                   "Только по просьбе сотрудника второго уровня.",
                   {"type": "object", "required": ["name", "description", "content"],
                    "properties": {"name": {"type": "string", "description": "короткое имя, напр. «Письмо поставщику»"},
                                   "description": {"type": "string", "description": "когда применять, одна строка"},
                                   "content": {"type": "string", "description": "инструкция, шаблоны, примеры"}}}),
    "delete_skill": (delete_skill, "Удалить общий навык по имени.",
                     {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}}),
    "list_topics": (list_topics, "Список групп и их топиков (номер и название).",
                    {"type": "object", "properties": {}}),
    "list_employees": (list_employees, "Зарегистрированные сотрудники: ФИО и отдел.",
                       {"type": "object", "properties": {}}),
    "read_messages": (read_messages, "Последние сообщения топика (журнал бота, без старой истории).",
                      {"type": "object", "required": ["group", "topic"],
                       "properties": {"group": GROUP_ARG, "topic": TOPIC_ARG,
                                      "limit": {"type": "integer", "description": "до 200, по умолчанию 50"}}}),
    "search_messages": (search_messages, "Поиск сообщений по словам во всех группах или в одной группе/топике.",
                        {"type": "object", "required": ["query"],
                         "properties": {"query": {"type": "string"}, "group": GROUP_ARG, "topic": TOPIC_ARG,
                                        "limit": {"type": "integer", "description": "до 100, по умолчанию 30"}}}),
    "draft_post": (draft_post, "Подготовить пост в топик. НЕ отправляет: автор запроса подтвердит кнопкой.",
                   {"type": "object", "required": ["group", "topic", "text"],
                    "properties": {"group": GROUP_ARG, "topic": TOPIC_ARG,
                                   "text": {"type": "string", "description": "Готовый текст поста, без Markdown"}}}),
    "draft_poll": (draft_poll, "Подготовить опрос в топик. НЕ отправляет: автор запроса подтвердит кнопкой.",
                   {"type": "object", "required": ["group", "topic", "question", "options"],
                    "properties": {"group": GROUP_ARG, "topic": TOPIC_ARG,
                                   "question": {"type": "string"},
                                   "options": {"type": "array", "items": {"type": "string"}},
                                   "anonymous": {"type": "boolean", "description": "по умолчанию нет"},
                                   "multiple": {"type": "boolean", "description": "несколько ответов, по умолчанию нет"}}}),
}


def tools_for(ctx: ToolContext) -> dict[str, Tool]:
    return COMMON_TOOLS | (LEVEL2_TOOLS if ctx.level2 else {})


def call_tool(ctx: ToolContext, name: str, args: dict) -> tuple[str, bool]:
    """Выполнить инструмент. Возвращает (текст результата, это ошибка)."""
    tool = tools_for(ctx).get(name)
    if tool is None:
        return f"Нет инструмента «{name}».", True
    try:
        return tool[0](ctx, args or {}), False
    except ToolError as e:
        return str(e), True
    except Exception as e:  # noqa: BLE001 — ошибку отдаём модели, бот не падает
        return f"Ошибка: {e}", True
