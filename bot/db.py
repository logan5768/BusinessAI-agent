import sqlite3
from contextlib import closing

from .config import CHAT_ID, DB_PATH


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init() -> None:
    with closing(_conn()) as c, c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS users (
                user_id     INTEGER PRIMARY KEY,
                full_name   TEXT NOT NULL,
                department  TEXT NOT NULL,
                username    TEXT,
                updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS bans (
                user_id    INTEGER PRIMARY KEY,
                full_name  TEXT NOT NULL,
                username   TEXT,
                banned_at  TEXT NOT NULL DEFAULT (datetime('now'))
            )"""
        )
        _migrate_topics(c)
        c.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        c.execute(
            """CREATE TABLE IF NOT EXISTS ai_answers (
                chat_id      INTEGER NOT NULL,
                answer_id    INTEGER NOT NULL,
                task_id      INTEGER NOT NULL,
                user_id      INTEGER NOT NULL,
                prompt       TEXT NOT NULL,
                created_at   TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (chat_id, answer_id)
            )"""
        )
        c.executescript(
            """CREATE TABLE IF NOT EXISTS messages (
                chat_id     INTEGER NOT NULL,
                thread_id   INTEGER NOT NULL,
                message_id  INTEGER NOT NULL,
                user_id     INTEGER,
                author      TEXT NOT NULL,
                text        TEXT NOT NULL,
                reply_to    INTEGER,
                date        TEXT NOT NULL,
                PRIMARY KEY (chat_id, message_id)
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts
                USING fts5(text, content='messages', content_rowid='rowid', tokenize='unicode61');
            CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
                INSERT INTO messages_fts(rowid, text) VALUES (new.rowid, new.text);
            END;
            CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
                INSERT INTO messages_fts(messages_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
            END;
            CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
                INSERT INTO messages_fts(messages_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
                INSERT INTO messages_fts(rowid, text) VALUES (new.rowid, new.text);
            END;
            CREATE TABLE IF NOT EXISTS drafts (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                request     TEXT NOT NULL,
                kind        TEXT NOT NULL,          -- post | poll
                chat_id     INTEGER NOT NULL,
                thread_id   INTEGER NOT NULL,
                body        TEXT NOT NULL,          -- JSON: text | question, options, anonymous, multiple
                created_at  TEXT NOT NULL DEFAULT (datetime('now'))
            );"""
        )


def _migrate_topics(c: sqlite3.Connection) -> None:
    """Топики обеих групп: ключ (chat_id, topic_id). Старые строки — из основной группы."""
    cols = [r["name"] for r in c.execute("PRAGMA table_info(topics)")]
    if cols and "chat_id" in cols:
        return
    c.execute(
        """CREATE TABLE topics_new (
            chat_id   INTEGER NOT NULL,
            topic_id  INTEGER NOT NULL,
            title     TEXT NOT NULL,
            PRIMARY KEY (chat_id, topic_id)
        )"""
    )
    if cols:
        c.execute("INSERT INTO topics_new SELECT ?, topic_id, title FROM topics", (CHAT_ID,))
        c.execute("DROP TABLE topics")
    c.execute("ALTER TABLE topics_new RENAME TO topics")


def save_answer(chat_id: int, answer_id: int, task_id: int, user_id: int, prompt: str) -> None:
    with closing(_conn()) as c, c:
        c.execute(
            """INSERT INTO ai_answers (chat_id, answer_id, task_id, user_id, prompt)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(chat_id, answer_id) DO UPDATE SET prompt=excluded.prompt""",
            (chat_id, answer_id, task_id, user_id, prompt),
        )


def get_answer(chat_id: int, answer_id: int) -> sqlite3.Row | None:
    with closing(_conn()) as c:
        return c.execute(
            "SELECT * FROM ai_answers WHERE chat_id = ? AND answer_id = ?", (chat_id, answer_id)
        ).fetchone()


def delete_answer(chat_id: int, answer_id: int) -> None:
    with closing(_conn()) as c, c:
        c.execute("DELETE FROM ai_answers WHERE chat_id = ? AND answer_id = ?", (chat_id, answer_id))


def purge_old_answers(hours: int) -> None:
    """Стереть контекст запросов, которые так и не закрыли кнопкой."""
    with closing(_conn()) as c, c:
        c.execute("DELETE FROM ai_answers WHERE created_at < datetime('now', ?)", (f"-{hours} hours",))


def get_setting(key: str) -> str | None:
    with closing(_conn()) as c:
        row = c.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None


def set_setting(key: str, value: str) -> None:
    with closing(_conn()) as c, c:
        c.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def save_user(user_id: int, full_name: str, department: str, username: str | None) -> None:
    with closing(_conn()) as c, c:
        c.execute(
            """INSERT INTO users (user_id, full_name, department, username)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET
                 full_name=excluded.full_name, department=excluded.department,
                 username=excluded.username, updated_at=datetime('now')""",
            (user_id, full_name, department, username),
        )


def get_user(user_id: int) -> sqlite3.Row | None:
    with closing(_conn()) as c:
        return c.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()


def list_users() -> list[sqlite3.Row]:
    with closing(_conn()) as c:
        return c.execute("SELECT * FROM users").fetchall()


def add_ban(user_id: int, full_name: str, username: str | None) -> None:
    with closing(_conn()) as c, c:
        c.execute(
            """INSERT INTO bans (user_id, full_name, username) VALUES (?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET
                 full_name=excluded.full_name, username=excluded.username""",
            (user_id, full_name, username),
        )


def remove_ban(user_id: int) -> None:
    with closing(_conn()) as c, c:
        c.execute("DELETE FROM bans WHERE user_id = ?", (user_id,))


def list_bans() -> list[sqlite3.Row]:
    with closing(_conn()) as c:
        return c.execute(
            """SELECT b.user_id, b.username, b.banned_at,
                      COALESCE(u.full_name, b.full_name) AS full_name, u.department
               FROM bans b LEFT JOIN users u USING (user_id)
               ORDER BY b.banned_at"""
        ).fetchall()


def set_topic_title(topic_id: int, title: str, chat_id: int = CHAT_ID) -> None:
    with closing(_conn()) as c, c:
        c.execute(
            "INSERT INTO topics (chat_id, topic_id, title) VALUES (?, ?, ?) "
            "ON CONFLICT(chat_id, topic_id) DO UPDATE SET title=excluded.title",
            (chat_id, topic_id, title),
        )


def touch_topic(chat_id: int, topic_id: int) -> None:
    """Запомнить топик, даже если его название пока неизвестно."""
    with closing(_conn()) as c, c:
        c.execute("INSERT OR IGNORE INTO topics (chat_id, topic_id, title) VALUES (?, ?, '')",
                  (chat_id, topic_id))


def all_topics(chat_id: int = CHAT_ID) -> list[sqlite3.Row]:
    with closing(_conn()) as c:
        return c.execute("SELECT topic_id, title FROM topics WHERE chat_id = ? AND title != ''",
                         (chat_id,)).fetchall()


def topics_of(chat_id: int) -> list[sqlite3.Row]:
    with closing(_conn()) as c:
        return c.execute("SELECT topic_id, title FROM topics WHERE chat_id = ? ORDER BY topic_id",
                         (chat_id,)).fetchall()


# --- журнал сообщений групп (для чтения и поиска ИИ помощником) ------------------------

def log_message(chat_id: int, thread_id: int, message_id: int, user_id: int | None,
                author: str, text: str, reply_to: int | None, date: str) -> None:
    with closing(_conn()) as c, c:
        c.execute(
            """INSERT INTO messages (chat_id, thread_id, message_id, user_id, author, text, reply_to, date)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(chat_id, message_id) DO UPDATE SET text=excluded.text""",
            (chat_id, thread_id, message_id, user_id, author, text, reply_to, date),
        )


def recent_messages(chat_id: int, thread_id: int, limit: int) -> list[sqlite3.Row]:
    with closing(_conn()) as c:
        rows = c.execute(
            "SELECT * FROM messages WHERE chat_id = ? AND thread_id = ? ORDER BY message_id DESC LIMIT ?",
            (chat_id, thread_id, limit),
        ).fetchall()
    return rows[::-1]


def search_messages(fts_query: str, chat_ids: list[int], thread_id: int | None, limit: int) -> list[sqlite3.Row]:
    sql = (f"SELECT m.* FROM messages_fts f JOIN messages m ON m.rowid = f.rowid "
           f"WHERE messages_fts MATCH ? AND m.chat_id IN ({','.join('?' * len(chat_ids))})")
    args: list = [fts_query, *chat_ids]
    if thread_id is not None:
        sql += " AND m.thread_id = ?"
        args.append(thread_id)
    sql += " ORDER BY m.date DESC LIMIT ?"
    args.append(limit)
    with closing(_conn()) as c:
        return c.execute(sql, args).fetchall()


# --- черновики постов и опросов от помощника -----------------------------------------

def add_draft(request: str, kind: str, chat_id: int, thread_id: int, body: str) -> int:
    with closing(_conn()) as c, c:
        cur = c.execute("INSERT INTO drafts (request, kind, chat_id, thread_id, body) VALUES (?, ?, ?, ?, ?)",
                        (request, kind, chat_id, thread_id, body))
        return cur.lastrowid


def drafts_for(request: str) -> list[sqlite3.Row]:
    with closing(_conn()) as c:
        return c.execute("SELECT * FROM drafts WHERE request = ? ORDER BY id", (request,)).fetchall()


def get_draft(draft_id: int) -> sqlite3.Row | None:
    with closing(_conn()) as c:
        return c.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()


def delete_draft(draft_id: int) -> None:
    with closing(_conn()) as c, c:
        c.execute("DELETE FROM drafts WHERE id = ?", (draft_id,))


def set_department(user_id: int, department: str) -> None:
    with closing(_conn()) as c, c:
        c.execute("UPDATE users SET department = ?, updated_at = datetime('now') WHERE user_id = ?",
                  (department, user_id))
