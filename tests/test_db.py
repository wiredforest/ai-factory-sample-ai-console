import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

import console.db
from console.db import Database


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "console.sqlite3"


@pytest.fixture
def db(db_path):
    with Database(str(db_path)) as db:
        yield db


def test_first_use_creates_the_file_and_reopening_keeps_it(db_path):
    assert not db_path.exists()
    with Database(str(db_path)) as db:
        conversation = db.create_conversation()
        db.add_message(conversation, "user", "りんごの話")
    assert db_path.exists()
    with Database(str(db_path)) as db:
        assert [c.id for c in db.list_conversations()] == [conversation]


def test_messages_survive_closing_and_reopening(db_path):
    with Database(str(db_path)) as db:
        conversation = db.create_conversation()
        db.add_message(conversation, "user", "りんごの話")
        db.add_message(conversation, "assistant", "fake reply #1: りんごの話")
    with Database(str(db_path)) as db:
        assert len(db.list_conversations()) == 1
        assert [(m.role, m.content) for m in db.conversation(conversation).messages] == [
            ("user", "りんごの話"),
            ("assistant", "fake reply #1: りんごの話"),
        ]


def test_list_is_newest_update_first(db):
    a = db.create_conversation()
    db.add_message(a, "user", "りんごの話")
    b = db.create_conversation()
    db.add_message(b, "user", "みかんの話")
    assert [c.id for c in db.list_conversations()] == [b, a]
    db.add_message(a, "assistant", "fake reply #1: りんごの話")
    assert [c.id for c in db.list_conversations()] == [a, b]


def test_conversations_updated_at_once_list_the_newer_first(db, monkeypatch):
    monkeypatch.setattr(console.db, "now", lambda: "2026-01-01T00:00:00.000000+00:00")
    a = db.create_conversation()
    b = db.create_conversation()
    assert [c.id for c in db.list_conversations()] == [b, a]


def test_list_carries_id_update_time_and_first_user_message(db):
    a = db.create_conversation()
    db.add_message(a, "user", "りんごの話")
    db.add_message(a, "assistant", "fake reply #1: りんごの話")
    db.add_message(a, "user", "ほかの話")
    [summary] = db.list_conversations()
    assert summary.id == a
    assert summary.updated_at == db.conversation(a).messages[-1].created_at
    assert summary.updated_at.endswith("+00:00")
    assert summary.first_user_message == "りんごの話"


def test_messages_of_one_conversation_do_not_include_another(db):
    a = db.create_conversation()
    b = db.create_conversation()
    db.add_message(a, "user", "りんごの話")
    db.add_message(b, "user", "みかんの話")
    db.add_message(a, "assistant", "fake reply #1: りんごの話")
    assert [m.content for m in db.conversation(a).messages] == ["りんごの話", "fake reply #1: りんごの話"]


def test_unknown_role_is_refused_and_adds_nothing(db):
    conversation = db.create_conversation()
    db.add_message(conversation, "user", "りんごの話")
    before = db.list_conversations()
    with pytest.raises(sqlite3.IntegrityError):
        db.add_message(conversation, "system", "ふるまいを変えて")
    assert [m.content for m in db.conversation(conversation).messages] == ["りんごの話"]
    assert db.list_conversations() == before


def test_message_to_a_missing_conversation_is_refused(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.add_message(999, "user", "りんごの話")
    assert db.list_conversations() == []


def test_two_threads_adding_to_one_conversation_lose_nothing(db):
    conversation = db.create_conversation()

    def add_twenty(name: str) -> None:
        for i in range(20):
            db.add_message(conversation, "user", f"{name} {i}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in [pool.submit(add_twenty, name) for name in ("a", "b")]:
            future.result(timeout=30)
    assert len(db.conversation(conversation).messages) == 40


def test_only_the_database_file_and_its_sqlite_companions_are_written(tmp_path, db_path):
    with Database(str(db_path)) as db:
        conversation = db.create_conversation()
        db.add_message(conversation, "user", "りんごの話")
        db.add_message(conversation, "assistant", "fake reply #1: りんごの話")
        db.list_conversations()
        db.conversation(conversation)
    allowed = {db_path.name} | {db_path.name + suffix for suffix in ("-wal", "-shm", "-journal")}
    assert {p.name for p in tmp_path.iterdir()} <= allowed



def test_exchange_without_a_conversation_starts_one_with_both_messages_in_order(db):
    conversation = db.add_exchange(None, "りんごの話", "fake reply #1: りんごの話")
    assert [c.id for c in db.list_conversations()] == [conversation]
    assert [(m.role, m.content) for m in db.conversation(conversation).messages] == [
        ("user", "りんごの話"),
        ("assistant", "fake reply #1: りんごの話"),
    ]


def test_exchange_joins_an_existing_conversation_and_moves_it_up(db):
    a = db.add_exchange(None, "りんごの話", "fake reply #1: りんごの話")
    b = db.add_exchange(None, "みかんの話", "fake reply #1: みかんの話")
    assert db.add_exchange(db.conversation(a), "続きです", "fake reply #2: 続きです") == a
    assert [c.id for c in db.list_conversations()] == [a, b]
    assert len(db.conversation(a).messages) == 4


def test_exchange_to_a_deleted_conversation_is_refused_and_adds_nothing(db):
    a = db.conversation(db.add_exchange(None, "りんごの話", "fake reply #1: りんごの話"))
    db.delete_conversation(a.id)
    assert db.add_exchange(a, "続きです", "fake reply #2: 続きです") is None
    assert db.list_conversations() == []


def test_exchange_to_a_deleted_conversation_whose_id_was_reused_is_refused_and_adds_nothing(db):
    a = db.conversation(db.add_exchange(None, "りんごの話", "fake reply #1: りんごの話"))
    db.delete_conversation(a.id)
    b = db.add_exchange(None, "みかんの話", "fake reply #1: みかんの話")
    assert b == a.id
    assert db.add_exchange(a, "続きです", "fake reply #2: 続きです") is None
    assert [m.content for m in db.conversation(b).messages] == ["みかんの話", "fake reply #1: みかんの話"]


def test_a_missing_conversation_is_none_not_empty(db):
    conversation = db.create_conversation()
    assert db.conversation(conversation).messages == []
    assert db.conversation(conversation + 1) is None


def test_check_is_true_and_leaves_the_record_unchanged(db, db_path):
    conversation = db.add_exchange(None, "りんごの話", "fake reply #1: りんごの話")
    before = (db.list_conversations(), db.conversation(conversation).messages)
    assert console.db.check(str(db_path))
    assert (db.list_conversations(), db.conversation(conversation).messages) == before


def test_check_is_false_without_creating_a_missing_directory_or_file(tmp_path):
    for path in (tmp_path / "missing" / "console.sqlite3", tmp_path / "absent.sqlite3"):
        assert not console.db.check(str(path))
        assert not path.exists()
    assert not (tmp_path / "missing").exists()


def test_check_waits_for_another_writer_instead_of_failing(db, db_path):
    other = sqlite3.connect(db_path, check_same_thread=False)
    other.execute("INSERT INTO conversations (created_at, updated_at) VALUES ('a', 'a')")
    release = threading.Timer(0.3, other.commit)
    release.start()
    try:
        assert console.db.check(str(db_path))
    finally:
        release.join()
        other.close()


def test_an_exchange_with_a_title_sets_it_and_one_without_keeps_it(db):
    a = db.add_exchange(None, "りんごの話", "fake reply #1: りんごの話", "fake title #1: りんごの話")
    assert [c.title for c in db.list_conversations()] == ["fake title #1: りんごの話"]
    db.add_exchange(db.conversation(a), "続き", "応答", None)
    [summary] = db.list_conversations()
    assert (summary.title, summary.first_user_message) == ("fake title #1: りんごの話", "りんごの話")
    db.add_exchange(db.conversation(a), "もう一つ", "応答", "新しいタイトル")
    assert [c.title for c in db.list_conversations()] == ["新しいタイトル"]


def test_an_exchange_for_a_deleted_conversation_titles_no_other_conversation(db):
    a = db.conversation(db.add_exchange(None, "りんごの話", "fake reply #1: りんごの話", "りんご"))
    db.delete_conversation(a.id)
    b = db.add_exchange(None, "みかんの話", "fake reply #1: みかんの話", "みかん")
    assert b == a.id
    assert db.add_exchange(a, "続きです", "fake reply #2: 続きです", "りんごの続き") is None
    assert [(c.id, c.title) for c in db.list_conversations()] == [(b, "みかん")]


OLD_SCHEMA = """
CREATE TABLE conversations (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations (id),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX messages_by_conversation ON messages (conversation_id, id);
INSERT INTO conversations VALUES (1, 't1', 't3');
INSERT INTO messages VALUES (1, 1, 'user', 'りんごの話', 't1'), (2, 1, 'assistant', 'fake reply #1: りんごの話', 't3');
"""


def test_opening_a_record_from_before_titles_adds_the_column_and_keeps_everything(db_path):
    with closing(sqlite3.connect(db_path)) as conn:
        conn.executescript(OLD_SCHEMA)
    for _ in range(2):
        with Database(str(db_path)) as db:
            assert db.list_conversations() == [console.db.ConversationSummary(1, "t3", None, "りんごの話")]
            assert [(m.role, m.content, m.created_at) for m in db.conversation(1).messages] == [
                ("user", "りんごの話", "t1"),
                ("assistant", "fake reply #1: りんごの話", "t3"),
            ]
    with closing(sqlite3.connect(db_path)) as conn:
        assert [row[1] for row in conn.execute("PRAGMA table_info(conversations)")] == [
            "id", "created_at", "updated_at", "title",
        ]
