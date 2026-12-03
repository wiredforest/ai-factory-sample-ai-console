"""会話とメッセージを SQLite の 1 ファイルに記録し、読み出す共有部品。"""

import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self, get_args

Role = Literal["user", "assistant"]

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    title TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations (id),
    role TEXT NOT NULL CHECK (role IN ({", ".join(f"'{role}'" for role in get_args(Role))})),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_by_conversation ON messages (conversation_id, id);
"""


@dataclass(frozen=True)
class ConversationSummary:
    id: int
    updated_at: str
    title: str | None
    first_user_message: str | None


@dataclass(frozen=True)
class Message:
    role: Role
    content: str
    created_at: str


@dataclass(frozen=True)
class Conversation:
    id: int
    # id は消された会話のものが使い直される。読んだ会話と同じかは、作成時刻も合わせて見分ける。
    created_at: str
    messages: list[Message]


def now() -> str:
    # 桁を固定する。isoformat() はマイクロ秒が 0 だと小数部を省き、文字列の順が時刻の順でなくなる。
    return datetime.now(UTC).isoformat(timespec="microseconds")


def check(path: str) -> bool:
    """path の記録を開き、会話の表を読み、書き込みを 1 回してロールバックする。すべてできたら True。

    記録の中身は変えない。ファイルが無ければ作らない (mode=rw)。
    """
    try:
        uri = Path(path).absolute().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, autocommit=True)) as conn:
            # 先に書き込みのロックを取る。読んでから書き込みに上がると、他の書き込みと重なったときに待たずに失敗する。
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("SELECT 1 FROM conversations LIMIT 1").fetchall()
                at = now()
                conn.execute("INSERT INTO conversations (created_at, updated_at) VALUES (?, ?)", (at, at))
            finally:
                conn.execute("ROLLBACK")
    except sqlite3.Error:
        return False
    return True


class Database:
    """1 つの接続をロックで守り、複数のスレッドから使えるようにする。書き込みは戻る前にコミットする。"""

    def __init__(self, path: str) -> None:
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)
        # title の列が無かった頃の記録には、開くときに列を足す。既存の行の title は空のまま。
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(conversations)")}
        if "title" not in columns:
            self._conn.execute("ALTER TABLE conversations ADD COLUMN title TEXT")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def create_conversation(self) -> int:
        at = now()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO conversations (created_at, updated_at) VALUES (?, ?)", (at, at)
            )
        return cur.lastrowid

    def add_message(self, conversation_id: int, role: Role, content: str) -> None:
        with self._lock, self._conn:
            self._insert_message(conversation_id, role, content)

    def add_exchange(
        self, conversation: Conversation | None, user: str, assistant: str, title: str | None = None
    ) -> int | None:
        """record_exchange と同じく記録し、会話の id だけを返す。"""
        recorded = self.record_exchange(conversation, user, assistant, title)
        return None if recorded is None else recorded[0]

    def record_exchange(
        self, conversation: Conversation | None, user: str, assistant: str, title: str | None = None
    ) -> tuple[int, list[Message]] | None:
        """user の発言と assistant の応答をこの順に 1 つのトランザクションで記録し、会話の id と記録した 2 つのメッセージを返す。

        conversation が None なら、同じトランザクションで新しい会話を作る。title が None でなければ、同じトランザクションで会話のタイトルを書き換える。
        読んだその会話がもう無ければ (同じ id の別の会話があっても) 何も記録せず None。途中で失敗したら何も残らない。
        """
        with self._lock, self._conn:
            if conversation is None:
                at = now()
                conversation_id = self._conn.execute(
                    "INSERT INTO conversations (created_at, updated_at) VALUES (?, ?)", (at, at)
                ).lastrowid
            else:
                conversation_id = conversation.id
                if self._conn.execute(
                    "SELECT 1 FROM conversations WHERE id = ? AND created_at = ?", (conversation_id, conversation.created_at)
                ).fetchone() is None:
                    return None
            recorded = [
                self._insert_message(conversation_id, "user", user),
                self._insert_message(conversation_id, "assistant", assistant),
            ]
            if title is not None:
                self._conn.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id))
        return conversation_id, recorded

    def _insert_message(self, conversation_id: int, role: Role, content: str) -> Message:
        # ロックを持ち、トランザクションの中で呼ぶ。記録したとおりのメッセージを返す。
        at = now()
        self._conn.execute(
            "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (conversation_id, role, content, at),
        )
        self._conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (at, conversation_id))
        return Message(role, content, at)

    def delete_conversation(self, conversation_id: int) -> bool:
        """その会話とメッセージをすべて 1 つのトランザクションで消してコミットする。そのような会話が無ければ何もせず False。

        途中で失敗したら何も消えない。
        """
        with self._lock, self._conn:
            # 先に有無を確かめる。読み取り専用の記録では、消す行が無くても DELETE が失敗する。
            if self._conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone() is None:
                return False
            # メッセージが先。会話を先に消すと外部キーの制約に掛かる。
            self._conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
            self._conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        return True

    def list_conversations(self) -> list[ConversationSummary]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT c.id, c.updated_at, c.title, (
                    SELECT m.content FROM messages m
                    WHERE m.conversation_id = c.id AND m.role = 'user'
                    ORDER BY m.id LIMIT 1
                )
                FROM conversations c
                ORDER BY c.updated_at DESC, c.id DESC
                """
            ).fetchall()
        return [ConversationSummary(*row) for row in rows]

    def conversation(self, conversation_id: int) -> Conversation | None:
        """その会話を、メッセージを記録した順に並べて返す。そのような会話が無ければ None。"""
        with self._lock:
            created = self._conn.execute(
                "SELECT created_at FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if created is None:
                return None
            rows = self._conn.execute(
                "SELECT role, content, created_at FROM messages WHERE conversation_id = ? ORDER BY id",
                (conversation_id,),
            ).fetchall()
        return Conversation(conversation_id, created[0], [Message(*row) for row in rows])
