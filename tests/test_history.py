import json
import os
import re
import sqlite3
from contextlib import closing

import pytest
from test_db import OLD_SCHEMA

from console.db import Database


@pytest.fixture
def db():
    with Database(os.environ["CONSOLE_DB_PATH"]) as db:
        yield db


def start_conversation(db: Database, first_message: str) -> int:
    conversation = db.create_conversation()
    db.add_message(conversation, "user", first_message)
    return conversation


def conversations(app) -> list[dict]:
    r = app.get("/api/conversations")
    assert r.status == 200
    assert r.headers["Content-Type"] == "application/json; charset=utf-8"
    return json.loads(r.body)["conversations"]


def test_empty_record_lists_no_conversations(start_app):
    r = start_app().get("/api/conversations")
    assert r.status == 200
    assert json.loads(r.body) == {"conversations": []}


def test_newest_update_comes_first_and_a_new_message_moves_it_up(start_app, db):
    a = start_conversation(db, "りんごの話")
    b = start_conversation(db, "みかんの話")
    app = start_app()
    assert [(c["id"], c["title"]) for c in conversations(app)] == [(b, "みかんの話"), (a, "りんごの話")]
    db.add_message(a, "assistant", "fake reply #1: りんごの話")
    assert [(c["id"], c["title"]) for c in conversations(app)] == [(a, "りんごの話"), (b, "みかんの話")]


def test_each_conversation_carries_id_title_and_iso_update_time(start_app, db):
    a = start_conversation(db, "りんごの話")
    db.add_message(a, "assistant", "fake reply #1: りんごの話")
    db.add_message(a, "user", "ほかの話")
    [conversation] = conversations(start_app())
    assert conversation == {"id": a, "title": "りんごの話", "updated_at": db.conversation(a).messages[-1].created_at}
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}\+00:00", conversation["updated_at"])


def test_title_is_cut_to_thirty_characters_only_past_thirty(start_app, db):
    thirty = "あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほ"
    assert len(thirty) == 30
    start_conversation(db, thirty + "ま")
    start_conversation(db, thirty)
    assert [c["title"] for c in conversations(start_app())] == [thirty, thirty + "…"]


def test_restarting_on_the_same_record_lists_the_same_conversations(start_app, db):
    start_conversation(db, "りんごの話")
    start_conversation(db, "みかんの話")
    first = start_app()
    before = conversations(first)
    first.stop()
    after = conversations(start_app())
    assert [c["title"] for c in after] == ["みかんの話", "りんごの話"]
    assert after == before


def test_page_reloads_the_list_on_conversation_updated(start_app):
    page = start_app().get("/").body.decode("utf-8")
    listener = re.search(r'document\.addEventListener\("conversation-updated", \(event\) => \{(.*?)\n  \}\);', page, re.DOTALL)
    assert listener and "loadHistory();" in listener.group(1)
    assert re.search(r'fetch\("/api/conversations"\)', page)
    assert "dataset.conversationId = conversation.id" in page


def send(app, conversation_id, text) -> dict:
    r = app.post_json("/api/messages", {"conversation_id": conversation_id, "text": text})
    assert r.status == 200
    return json.loads(r.body)


def opened(app, conversation_id) -> list[dict]:
    r = app.get(f"/api/conversations/{conversation_id}")
    assert r.status == 200
    assert r.headers["Content-Type"] == "application/json; charset=utf-8"
    body = json.loads(r.body)
    assert body["id"] == conversation_id
    return body["messages"]


def roles_and_texts(messages: list[dict]) -> list[tuple[str, str]]:
    return [(m["role"], m["text"]) for m in messages]


def test_opening_a_conversation_returns_only_its_messages_in_order(start_app, db):
    app = start_app()
    a = send(app, None, "りんごの話")["conversation_id"]
    b = send(app, None, "みかんの話")["conversation_id"]
    messages = opened(app, a)
    assert roles_and_texts(messages) == [("user", "りんごの話"), ("assistant", "fake reply #1: りんごの話")]
    assert "みかん" not in json.dumps(messages, ensure_ascii=False)
    assert [m["created_at"] for m in messages] == [m.created_at for m in db.conversation(a).messages]
    assert roles_and_texts(opened(app, b)) == [("user", "みかんの話"), ("assistant", "fake reply #1: みかんの話")]


def test_continuing_an_opened_conversation_keeps_one_conversation_and_survives_restarts(start_app):
    app = start_app()
    a = send(app, None, "りんごの話")["conversation_id"]
    b = send(app, None, "みかんの話")["conversation_id"]
    app.stop()
    app = start_app()
    assert len(opened(app, a)) == 2
    reply = send(app, a, "続きです")
    assert reply["conversation_id"] == a
    assert reply["messages"][-1] == {
        "role": "assistant",
        "text": "fake reply #2: 続きです",
        "created_at": opened(app, a)[-1]["created_at"],
    }
    titles = [(a, "fake title #2: 続きです"), (b, "fake title #1: みかんの話")]
    assert [(c["id"], c["title"]) for c in conversations(app)] == titles
    app.stop()
    app = start_app()
    assert [(c["id"], c["title"]) for c in conversations(app)] == titles
    assert roles_and_texts(opened(app, a)) == [
        ("user", "りんごの話"),
        ("assistant", "fake reply #1: りんごの話"),
        ("user", "続きです"),
        ("assistant", "fake reply #2: 続きです"),
    ]


def test_a_conversation_with_no_messages_opens_empty(start_app, db):
    conversation = db.create_conversation()
    assert opened(start_app(), conversation) == []


@pytest.mark.parametrize(
    "raw_id", ["99999", "abc", "0", "-1", "01", "1.0", "%EF%BC%91", "%31", "", "1/", str(2**63), "9" * 40]
)
def test_unknown_or_non_integer_ids_are_not_found(start_app, raw_id):
    app = start_app()
    send(app, None, "りんごの話")
    r = app.get(f"/api/conversations/{raw_id}")
    assert r.status == 404
    assert r.headers["Content-Type"] == "application/json; charset=utf-8"
    assert json.loads(r.body) == {"error": "conversation_not_found"}


def test_opening_without_the_record_is_unavailable(start_app, tmp_path):
    app = start_app(CONSOLE_DB_PATH=str(tmp_path / "missing" / "console.sqlite3"))
    r = app.get("/api/conversations/1")
    assert r.status == 503
    assert json.loads(r.body)["error"] == "db_unavailable"


def row_counts() -> tuple[int, int]:
    with closing(sqlite3.connect(os.environ["CONSOLE_DB_PATH"])) as conn:
        return conn.execute("SELECT (SELECT count(*) FROM conversations), (SELECT count(*) FROM messages)").fetchone()


def test_deleting_a_conversation_removes_it_and_its_messages_and_leaves_the_others(start_app):
    app = start_app()
    a = send(app, None, "りんごの話")["conversation_id"]
    b = send(app, None, "みかんの話")["conversation_id"]
    kept = opened(app, b)
    r = app.delete(f"/api/conversations/{a}")
    assert r.status == 200
    assert r.headers["Content-Type"] == "application/json; charset=utf-8"
    assert json.loads(r.body) == {"id": a}
    assert [(c["id"], c["title"]) for c in conversations(app)] == [(b, "fake title #1: みかんの話")]
    assert app.get(f"/api/conversations/{a}").status == 404
    assert opened(app, b) == kept
    with Database(os.environ["CONSOLE_DB_PATH"]) as reopened:
        assert reopened.conversation(a) is None
        assert [c.id for c in reopened.list_conversations()] == [b]


@pytest.mark.parametrize("raw_id", ["999", "0", "01", "abc"])
def test_deleting_an_unknown_or_non_integer_id_is_not_found_and_deletes_nothing(start_app, raw_id):
    app = start_app()
    send(app, None, "りんごの話")
    before = row_counts()
    r = app.delete(f"/api/conversations/{raw_id}")
    assert r.status == 404
    assert json.loads(r.body) == {"error": "conversation_not_found"}
    assert row_counts() == before


def test_deleting_from_a_read_only_record_fails_and_keeps_the_conversation(start_app, db):
    conversation = start_conversation(db, "りんごの話")
    db.add_message(conversation, "assistant", "fake reply #1: りんごの話")
    os.chmod(os.environ["CONSOLE_DB_PATH"], 0o444)
    app = start_app()
    r = app.delete(f"/api/conversations/{conversation}")
    assert r.status == 503
    assert json.loads(r.body) == {"error": "db_write_failed", "message": "会話を削除できませんでした"}
    assert [c["id"] for c in conversations(app)] == [conversation]
    assert len(opened(app, conversation)) == 2
    # 無い会話は、書けない記録でも「無い」と答える。
    assert app.delete("/api/conversations/999").status == 404


def test_deleting_without_the_record_is_unavailable(start_app, tmp_path):
    app = start_app(CONSOLE_DB_PATH=str(tmp_path / "missing" / "console.sqlite3"))
    r = app.delete("/api/conversations/1")
    assert r.status == 503
    assert json.loads(r.body)["error"] == "db_unavailable"


def test_a_refused_or_unreachable_delete_ends_without_a_page_error(start_app):
    # 消せなかったら、「会話を削除できませんでした」を出し、削除ボタンを押せるように戻し、一覧から外さずに終える。
    # 投げると呼び出し元 (削除の click) が Promise を受けていないので未処理の拒否になり、ページのエラーとして出る (#110)。
    page = start_app().get("/").body.decode("utf-8")
    delete = re.search(r"async function deleteConversation\(conversation, button\) \{\n(.*?)\n  \}\n", page, re.DOTALL).group(1)
    assert 'remove.addEventListener("click", () => deleteConversation(conversation, remove));' in page
    unreachable = re.search(r"\} catch \(error\) \{\n(.*?)\n +\}\n", delete, re.DOTALL).group(1)
    refused = re.search(r"if \(!response\.ok\) \{\n(.*?)\n +\}\n", delete, re.DOTALL).group(1)
    for branch in (unreachable, refused):
        assert "throw" not in branch
        assert "deleteError.hidden = false;" in branch
        assert "button.disabled = false;" in branch
        assert branch.rstrip().endswith("return;")
    # 一覧から外すのは、消せたと分かったあとだけ。
    assert delete.index(refused) < delete.index("item.remove();")


def test_page_opens_the_selected_conversation_in_the_chat_area(start_app):
    page = start_app().get("/").body.decode("utf-8")
    assert re.search(r'addEventListener\("click", \(\) => openConversation\(conversation\.id\)\)', page)
    assert "fetch(`/api/conversations/${conversationId}`)" in page
    assert re.search(r'item\.setAttribute\("aria-current", "true"\)', page)
    assert re.search(r'item\.removeAttribute\("aria-current"\)', page)
    opened_listener = re.search(r'document\.addEventListener\("conversation-opened", \(event\) => \{(.*?)\n  \}\);', page, re.DOTALL)
    assert opened_listener
    body = opened_listener.group(1)
    assert "chatMessages.replaceChildren();" in body
    assert "addBubble(message.role, message.text, message.created_at)" in body
    assert "currentConversationId = conversationId;" in body


def test_a_send_result_waits_until_the_conversation_chosen_from_the_history_has_opened(start_app):
    # 履歴でクリックしてから開き終わるまでに送信の失敗が返っても、送った会話のものとして入力欄に戻さない (#42)。
    page = start_app().get("/").body.decode("utf-8")
    opening = re.search(r"async function openConversation\(conversationId\) \{\n(.*?)\n  \}\n", page, re.DOTALL).group(1)
    # クリックした時点で、GET より前に知らせる。
    assert opening.index('new CustomEvent("conversation-opening")') < opening.index("await fetch(")
    # 開けなかったら、最後に選んだ会話のときだけ待ちを解く。
    assert re.search(r'catch \(error\) \{.*?if \(request === openRequest\) document\.dispatchEvent\(new CustomEvent\("conversation-open-failed"\)\);', opening, re.DOTALL)
    assert 'document.addEventListener("conversation-opening", () => {' in page
    assert 'document.addEventListener("conversation-open-failed", settleOpening);' in page
    # 送信の結果は、開いている途中ならその結果が分かるまで待ってから、出し先を決める。
    still_shown = re.search(r"async function stillShown\(view\) \{\n(.*?)\n  \}\n", page, re.DOTALL).group(1)
    assert still_shown.index("while (opening) await opening.promise;") < still_shown.index("return view === chatView;")
    # 開き終わったら、会話の領域を替えたと記録してから待ちを解く。待っていた結果は、開いた会話には出ない。
    opened = re.search(r'document\.addEventListener\("conversation-opened", \(event\) => \{(.*?)\n  \}\);', page, re.DOTALL).group(1)
    assert opened.index("chatView++;") < opened.index("settleOpening();")


def test_a_failed_send_returns_to_the_composer_when_its_conversation_was_reopened(start_app):
    # 送信中に別の会話を選んでから元の会話を開き直していたら、失敗は同じ会話のものとして入力欄に戻す (#48)。
    page = start_app().get("/").body.decode("utf-8")
    reopened = re.search(r"function reopened\(origin\) \{\n(.*?)\n  \}\n", page, re.DOTALL).group(1)
    # 開き直した会話が送った会話のときだけ。新しい会話 (null) から送ったものは、いま新しい会話を出していても別の会話。
    assert reopened.strip() == "return origin.conversationId !== null && origin.conversationId === currentConversationId;"
    send = re.search(r"async function sendMessage\(\) \{\n(.*?)\n  \}\n", page, re.DOTALL).group(1)
    branches = re.findall(
        r"if \(await stillShown\(view\)\) showUnsent\(bubble, text, (.+?), origin\);\n"
        r" +else if \(reopened\(origin\)\) showUnsent\(addBubble\(\"user\", text\), text, (.+?), origin\);\n"
        r" +else showUnsentElsewhere\(origin, text, (.+?)\);",
        send,
    )
    # サーバに届かないときも、!response.ok のときも、待ってから決める。開き直した領域には吹き出しを出し直し、それ以外は領域の外に知らせる。
    assert [set(b) for b in branches] == [{'"AI に繋がりません"'}, {"message"}]
    # 開き直した会話の送り直しは、今の会話 (= 送った会話) の id へ送られ、前の失敗の吹き出しを置き換える。
    assert "body: JSON.stringify({ conversation_id: currentConversationId, text })," in send
    assert send.index("unsent.forEach((element) => element.remove());") < send.index('const bubble = addBubble("user", text);')
    show_unsent = re.search(r"function showUnsent\(bubble, text, message, origin\) \{\n(.*?)\n  \}\n", page, re.DOTALL).group(1)
    assert "unsent = [bubble, notice];" in show_unsent
    assert "if (!composerText.value) composerText.value = text;" in show_unsent
    # 成功したときは、今までどおり送ったときの領域を出したままのときだけ応答を足す。
    assert "reopened(" not in send.split("const { conversation_id, messages } = await response.json();", 1)[1]


def history_section(page: str) -> str:
    return re.search(r'<section id="history">.*?</section>', page, re.DOTALL).group(0)


def load_history_source(page: str) -> str:
    return re.search(r"async function loadHistory\(\) \{\n(.*?)\n  \}\n", page, re.DOTALL).group(1)


def test_page_has_an_unreadable_notice_apart_from_the_empty_one_and_both_start_hidden(start_app):
    history = history_section(start_app().get("/").body.decode("utf-8"))
    assert '<p class="empty" hidden>会話がまだありません</p>' in history
    notice = re.search(r'<p class="history-error" hidden>([^<]+)</p>', history)
    assert notice
    assert "読めませんでした" in notice.group(1)
    assert "会話がまだありません" not in notice.group(1)


def test_a_503_and_a_failed_fetch_both_go_to_the_unreadable_notice(start_app):
    source = load_history_source(start_app().get("/").body.decode("utf-8"))
    attempt, failure = re.fullmatch(r"(?s).*?try \{\n(.*?)\n    \} catch \(error\) \{\n(.*?)\n    \}\n.*", source).groups()
    # fetch が投げても、503 などで !response.ok になっても、同じ catch に入る。
    assert 'await fetch("/api/conversations")' in attempt
    assert re.search(r"if \(!response\.ok\) throw ", attempt)
    assert "response.json()" in attempt
    assert "historyError.hidden = false;" in failure
    assert "historyEmpty.hidden = true;" in failure
    assert "historyList.replaceChildren();" in failure
    # 一覧を読めたら、前に出した「読めなかった」表示は消す。
    succeeded = source.split(failure, 1)[1]
    assert "historyError.hidden = true;" in succeeded
    assert "historyEmpty.hidden = conversations.length > 0;" in succeeded


def test_the_listed_title_is_the_latest_conversation_title_or_else_the_first_user_message(start_app, db):
    a = db.add_exchange(None, "りんごの話", "fake reply #1: りんごの話")
    app = start_app()
    assert [c["title"] for c in conversations(app)] == ["りんごの話"]
    send(app, a, "続き")
    assert [c["title"] for c in conversations(app)] == ["fake title #2: 続き"]
    db.add_exchange(db.conversation(a), "もう一つ", "途中で切れた応答", None)
    assert [c["title"] for c in conversations(app)] == ["fake title #2: 続き"]
    db.add_exchange(db.conversation(a), "まだ続き", "応答", "あ" * 31)
    assert [c["title"] for c in conversations(app)] == ["あ" * 30 + "…"]


def test_a_record_from_before_titles_lists_the_first_user_message(start_app):
    path = os.environ["CONSOLE_DB_PATH"]
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(OLD_SCHEMA)
    app = start_app()
    assert conversations(app) == [{"id": 1, "title": "りんごの話", "updated_at": "t3"}]
    app.stop()
    assert conversations(start_app()) == [{"id": 1, "title": "りんごの話", "updated_at": "t3"}]


def test_an_unreadable_history_ends_without_a_page_error(start_app):
    # 一覧が読めないときは、「読めませんでした」を出して終える。投げると呼び出し元 (読み込み時・送信や削除のあとの読み直し)
    # が Promise を受けていないので未処理の拒否になり、ページのエラーとして出る (#108)。
    page = start_app().get("/").body.decode("utf-8")
    failure = re.search(r"\} catch \(error\) \{\n(.*?)\n    \}\n", load_history_source(page), re.DOTALL).group(1)
    assert "throw" not in failure
    assert failure.rstrip().endswith("return;")
    # 呼び出し元はどれも拒否を受けないので、loadHistory が拒否を返さないことに頼っている。
    assert len(re.findall(r"^ +loadHistory\(\);$", page, re.MULTILINE)) == 3
