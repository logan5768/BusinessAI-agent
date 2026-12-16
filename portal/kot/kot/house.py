"""«Домик» помощника: всё, к чему у него есть доступ, — и только это.

  files/    файлы из чатов своего уровня (складывает сам помощник)
  secrets/  ключи к документам компании своего уровня (connectors.yaml), kot.env
  memory/   память отделов
  skills/   навыки (инструкции); встроенные (kot/skills) кладутся сюда при запуске, если их нет
  work/     пустая рабочая папка ИИ-агента
  house.db  индекс файлов, контекст ответов, черновики, ожидания уточнений
"""

import json
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .extract import extract

MEMORY_LIMIT = 6000
PERSON_LIMIT = 1500    # заметок об одном сотруднике
DIGEST_DAYS = 7        # пересказ за неделю — в контексте; старше — архив (не удаляется, ищется инструментом)
SKILL_LIMIT = 8000
BUILTIN_SKILLS = Path(__file__).parent / "skills"   # навыки, которые идут вместе с образом


def safe_name(name: str) -> str:
    clean = re.sub(r"[^\w \-.]", "", name or "", flags=re.UNICODE).strip(" .")[:80]
    return clean or "file"


class House:
    def __init__(self, root: Path):
        self.root = root
        for d in ("files", "secrets", "memory", "skills", "work"):
            (root / d).mkdir(parents=True, exist_ok=True)
        # встроенные навыки из образа: кладём в домик, если их там ещё нет (свои правки и навыки Кота не затираем)
        for f in BUILTIN_SKILLS.glob("*.md"):
            dst = root / "skills" / f.name
            if not dst.exists():
                dst.write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
        self.db_path = root / "house.db"
        with closing(self._conn()) as c, c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS files (
                id INTEGER PRIMARY KEY, attachment_id INTEGER UNIQUE, filename TEXT, path TEXT,
                place TEXT, sender TEXT, created_at TEXT, text TEXT);
            CREATE TABLE IF NOT EXISTS answers (
                answer_id INTEGER PRIMARY KEY, task_id INTEGER, user_id INTEGER, chat_id INTEGER,
                topic_id INTEGER, prompt TEXT, created_at TEXT DEFAULT (datetime('now')));
            CREATE TABLE IF NOT EXISTS drafts (
                id INTEGER PRIMARY KEY, request TEXT, kind TEXT, body TEXT, requester_id INTEGER,
                chat_id INTEGER, topic_id INTEGER, preview_id INTEGER, status TEXT DEFAULT 'new');
            CREATE TABLE IF NOT EXISTS pending (
                chat_id INTEGER, topic_id INTEGER, user_id INTEGER, kind TEXT, ref INTEGER, ask_id INTEGER,
                PRIMARY KEY (chat_id, topic_id, user_id));
            CREATE TABLE IF NOT EXISTS processed (task_id INTEGER PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS people (
                user_id INTEGER PRIMARY KEY, name TEXT, notes TEXT DEFAULT '[]', updated_at TEXT);
            CREATE TABLE IF NOT EXISTS digests (
                topic_id INTEGER, day TEXT, place TEXT, text TEXT, PRIMARY KEY (topic_id, day));
            CREATE TABLE IF NOT EXISTS digest_state (topic_id INTEGER PRIMARY KEY, last_id INTEGER);
            CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
            """)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path)
        c.row_factory = sqlite3.Row
        return c

    def q(self, sql: str, args=()) -> list[sqlite3.Row]:
        with closing(self._conn()) as c, c:
            return c.execute(sql, args).fetchall()

    def x(self, sql: str, args=()) -> int:
        with closing(self._conn()) as c, c:
            return c.execute(sql, args).lastrowid

    # --- обработанные задачи (не отвечать дважды после перезапуска) ---------------------
    def seen(self, task_id: int) -> bool:
        return bool(self.q("SELECT 1 FROM processed WHERE task_id = ?", (task_id,)))

    def mark(self, task_id: int) -> None:
        self.x("INSERT OR IGNORE INTO processed (task_id) VALUES (?)", (task_id,))

    # --- файлы -----------------------------------------------------------------------
    def store_file(self, attachment_id: int, filename: str, data: bytes, place: str, sender: str,
                   created_at: str) -> int:
        existing = self.q("SELECT id FROM files WHERE attachment_id = ?", (attachment_id,))
        if existing:
            return existing[0]["id"]
        d = datetime.now(timezone.utc)
        rel = Path("files") / f"{d:%Y}" / f"{d:%m}" / f"{uuid.uuid4().hex[:8]}-{safe_name(filename)}"
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return self.x("INSERT INTO files (attachment_id, filename, path, place, sender, created_at, text) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (attachment_id, filename, str(rel), place, sender, created_at, extract(filename, data)))

    def search_files(self, query: str, limit: int = 20) -> list[dict]:
        words = [w.casefold() for w in re.findall(r"\w+", query) if len(w) > 1]
        if not words:
            return []
        out = []
        for r in self.q("SELECT id, attachment_id, filename, place, sender, created_at, text FROM files ORDER BY id DESC"):
            hay = f"{r['filename']} {r['place']} {r['text'] or ''}".casefold()
            score = sum(hay.count(w[:-2] if len(w) > 5 else w) for w in words)
            if score:
                i = hay.find(words[0][:-2] if len(words[0]) > 5 else words[0])
                snippet = (r["text"] or "")[max(0, i - 80): i + 160].replace("\n", " ") if i >= 0 else ""
                out.append({"id": r["id"], "attachment_id": r["attachment_id"], "filename": r["filename"], "place": r["place"], "sender": r["sender"],
                            "created_at": r["created_at"], "snippet": snippet, "score": score})
        return sorted(out, key=lambda x: -x["score"])[:limit]

    def read_file(self, file_id: int, limit: int = 30000) -> dict | None:
        rows = self.q("SELECT id, filename, place, sender, created_at, text FROM files WHERE id = ?", (file_id,))
        if not rows:
            return None
        r = dict(rows[0])
        r["text"] = (r["text"] or "")[:limit]
        return r

    # --- память отделов и навыки -----------------------------------------------------------
    def _memory_file(self, dept: str) -> Path:
        return self.root / "memory" / f"{safe_name(dept or 'Без отдела')}.md"

    # --- память о людях: кто есть кто, как называют, чем занимается (как USER.md у агентов) --------
    def person(self, user_id: int) -> list[str]:
        rows = self.q("SELECT notes FROM people WHERE user_id = ?", (user_id,))
        return json.loads(rows[0]["notes"]) if rows else []

    def set_person(self, user_id: int, name: str, notes: list[str]) -> None:
        self.x("INSERT OR REPLACE INTO people (user_id, name, notes, updated_at) VALUES (?, ?, ?, ?)",
               (user_id, name, json.dumps(notes, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))

    def people(self) -> list[sqlite3.Row]:
        return self.q("SELECT * FROM people WHERE notes != '[]' ORDER BY name")

    # --- сводки по топикам (ночью) --------------------------------------------------------------
    def digest_last(self, topic_id: int) -> int:
        rows = self.q("SELECT last_id FROM digest_state WHERE topic_id = ?", (topic_id,))
        return rows[0]["last_id"] if rows else 0

    def save_digest(self, topic_id: int, day: str, place: str, text: str, last_id: int) -> None:
        if text:
            old = self.q("SELECT text FROM digests WHERE topic_id = ? AND day = ?", (topic_id, day))
            if old:   # второй прогон за день — дописать
                text = old[0]["text"] + "\n" + text
            self.x("INSERT OR REPLACE INTO digests VALUES (?, ?, ?, ?)", (topic_id, day, place, text))
        self.x("INSERT OR REPLACE INTO digest_state VALUES (?, ?)", (topic_id, last_id))

    def digests(self, topic_id: int | None = None, days: int = DIGEST_DAYS) -> list[sqlite3.Row]:
        where, args = ("AND topic_id = ?", (topic_id,)) if topic_id else ("", ())
        return self.q(f"SELECT * FROM digests WHERE day >= date('now', ?) {where} ORDER BY day DESC, place",
                      (f"-{days} days", *args))

    def search_digests(self, query: str, limit: int = 12) -> list[dict]:
        """Архив сводок за всё время: поиск по словам (как search_files), свежее выше при равном счёте."""
        words = [w.casefold() for w in re.findall(r"\w+", query or "") if len(w) > 1]
        if not words:
            return []
        out = []
        for r in self.q("SELECT * FROM digests ORDER BY day DESC"):
            hay = f"{r['place']} {r['text']}".casefold()
            score = sum(hay.count(w[:-2] if len(w) > 5 else w) for w in words)
            if score:
                out.append({"day": r["day"], "place": r["place"], "text": r["text"], "score": score})
        return sorted(out, key=lambda x: -x["score"])[:limit]   # сортировка устойчивая: при равном счёте свежее выше

    def get(self, key: str) -> str | None:
        rows = self.q("SELECT value FROM kv WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def put(self, key: str, value: str) -> None:
        self.x("INSERT OR REPLACE INTO kv VALUES (?, ?)", (key, value))

    def memory(self, dept: str) -> list[str]:
        f = self._memory_file(dept)
        return [l[2:] for l in f.read_text(encoding="utf-8").splitlines() if l.startswith("- ")] if f.exists() else []

    def set_memory(self, dept: str, lines: list[str]) -> None:
        self._memory_file(dept).write_text("".join(f"- {l}\n" for l in lines), encoding="utf-8")

    def skills(self) -> list[tuple[str, str]]:
        out = []
        for f in sorted((self.root / "skills").glob("*.md")):
            out.append((f.stem, f.read_text(encoding="utf-8").split("\n", 1)[0].lstrip("# ").strip()))
        return out

    def skill_path(self, name: str) -> Path:
        return self.root / "skills" / f"{safe_name(name)}.md"

    # --- ответы, черновики, ожидания ------------------------------------------------------------
    def save_answer(self, answer_id, task_id, user_id, chat_id, topic_id, prompt) -> None:
        self.x("INSERT OR REPLACE INTO answers (answer_id, task_id, user_id, chat_id, topic_id, prompt) "
               "VALUES (?, ?, ?, ?, ?, ?)", (answer_id, task_id, user_id, chat_id, topic_id or 0, prompt))

    def answer(self, answer_id: int) -> sqlite3.Row | None:
        rows = self.q("SELECT * FROM answers WHERE answer_id = ?", (answer_id,))
        return rows[0] if rows else None

    def drop_answer(self, answer_id: int) -> None:
        self.x("DELETE FROM answers WHERE answer_id = ?", (answer_id,))

    def add_draft(self, request: str, kind: str, body: dict, requester_id: int) -> int:
        return self.x("INSERT INTO drafts (request, kind, body, requester_id) VALUES (?, ?, ?, ?)",
                      (request, kind, json.dumps(body, ensure_ascii=False), requester_id))

    def add_done(self, request: str, kind: str, body: dict, requester_id: int) -> int:
        """Действие уже выполнено (сообщение коллеге, напоминание, событие) — под ответом будет «Отменить»."""
        did = self.add_draft(request, kind, body, requester_id)
        self.set_draft(did, status="done")
        return did

    def done_for(self, request: str) -> list[sqlite3.Row]:
        return self.q("SELECT * FROM drafts WHERE request = ? AND status = 'done' ORDER BY id", (request,))

    def drafts_for(self, request: str) -> list[sqlite3.Row]:
        return self.q("SELECT * FROM drafts WHERE request = ? AND status = 'new' ORDER BY id", (request,))

    def draft(self, draft_id: int) -> sqlite3.Row | None:
        rows = self.q("SELECT * FROM drafts WHERE id = ?", (draft_id,))
        return rows[0] if rows else None

    def set_draft(self, draft_id: int, **fields) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.x(f"UPDATE drafts SET {cols} WHERE id = ?", (*fields.values(), draft_id))

    def set_pending(self, chat_id, topic_id, user_id, kind, ref, ask_id) -> None:
        self.x("INSERT OR REPLACE INTO pending VALUES (?, ?, ?, ?, ?, ?)",
               (chat_id, topic_id or 0, user_id, kind, ref, ask_id))

    def pop_pending(self, chat_id, topic_id, user_id) -> sqlite3.Row | None:
        rows = self.q("SELECT * FROM pending WHERE chat_id = ? AND topic_id = ? AND user_id = ?",
                      (chat_id, topic_id or 0, user_id))
        if rows:
            self.x("DELETE FROM pending WHERE chat_id = ? AND topic_id = ? AND user_id = ?",
                   (chat_id, topic_id or 0, user_id))
        return rows[0] if rows else None
