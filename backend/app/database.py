"""All SQL lives here."""

import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA.read_text(encoding="utf-8"))
        path.chmod(0o600)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _all(self, sql, args=()):
        with self._connect() as db:
            return [dict(row) for row in db.execute(sql, args)]

    def _one(self, sql, args=()):
        rows = self._all(sql, args)
        return rows[0] if rows else None

    # Conversations

    def conversations(self):
        return self._all(
            "SELECT id, title, created_at, updated_at FROM conversations "
            "ORDER BY updated_at DESC"
        )

    def conversation(self, conversation_id: str):
        return self._one("SELECT * FROM conversations WHERE id = ?", (conversation_id,))

    def create_conversation(self, title: str, system_prompt: str):
        conversation_id = uuid.uuid4().hex
        with self._connect() as db:
            db.execute(
                "INSERT INTO conversations (id, title, system_prompt) VALUES (?, ?, ?)",
                (conversation_id, title, system_prompt),
            )
        return self.conversation(conversation_id)

    def rename_conversation(self, conversation_id: str, title: str):
        with self._connect() as db:
            db.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id))

    def set_context_start(self, conversation_id: str, message_id: int):
        with self._connect() as db:
            db.execute(
                "UPDATE conversations SET context_start = ? WHERE id = ?",
                (message_id, conversation_id),
            )

    def delete_conversation(self, conversation_id: str):
        with self._connect() as db:
            db.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))

    # Messages

    def messages(self, conversation_id: str):
        return self._all(
            "SELECT id, role, content, thinking, model, status, tokens, seconds, created_at "
            "FROM messages WHERE conversation_id = ? ORDER BY id",
            (conversation_id,),
        )

    def add_message(self, conversation_id: str, role: str, content: str, **extra):
        columns = ["conversation_id", "role", "content", *extra]
        marks = ", ".join("?" * len(columns))
        with self._connect() as db:
            message_id = db.execute(
                f"INSERT INTO messages ({', '.join(columns)}) VALUES ({marks})",
                (conversation_id, role, content, *extra.values()),
            ).lastrowid
            db.execute(
                "UPDATE conversations SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                "WHERE id = ?",
                (conversation_id,),
            )
        return self._one("SELECT * FROM messages WHERE id = ?", (message_id,))

    def delete_message(self, message_id: int):
        with self._connect() as db:
            db.execute("DELETE FROM messages WHERE id = ?", (message_id,))
