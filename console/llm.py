"""会話のメッセージ全体を AI に渡し、応答の全文と会話のタイトルを受け取る。CONSOLE_LLM で偽の応答役に切り替える。"""

import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol, TypedDict

API_URL = "https://api.anthropic.com/v1"
API_VERSION = "2023-06-01"
# Haiku 5.5 は考えてから答え、その分も max_tokens を使う。検索に時間がかかり、ストリーミングはしないので長く待つ。
MAX_TOKENS = 4096
REPLY_TIMEOUT_S = 90
CHECK_TIMEOUT_S = 5

# stop_reason ごとに応答の本文へ添える一文。end_turn・stop_sequence の応答には何も添えない。
TRUNCATED_NOTE = "[この応答は長さの上限に達したため、ここで途中で切れています]"
REFUSED_NOTE = "[AI はこの依頼に答えるのを断りました]"
UNFINISHED_NOTE = "[AI が検索の途中で止まったため、この応答は完成していません]"

# 検索の途中で止まった (pause_turn の) 応答の続きを取りに行くのは、最初の送信の後に最大 PAUSE_CONTINUES 回まで。
PAUSE_CONTINUES = 2

# web search ツール。検索するかどうかは AI に任せ、1 回の応答で検索するのは最大 SEARCH_MAX_USES 回まで。
# 版はモデルから決める。検索結果を絞り込む版に対応するモデルはここに並べ、ほかのモデル (Haiku 5.5 や一覧に無い名前) は基本の版を使う。
SEARCH_MAX_USES = 3
SEARCH_TOOL_BASIC = "web_search_20250305"
SEARCH_TOOL_FILTERING = "web_search_20260209"
FILTERING_SEARCH_MODELS = frozenset({"claude-sonnet-5-5", "claude-opus-5-5"})

# 検索を使った応答の本文の後に置く出典の欄の見出し。欄の形は cited が決める。
SOURCES_HEADING = "出典:"

# 検索の結果がエラーだった応答の本文の後に、本文が伝えるかどうかに関わらず 1 回だけ添える一文。
# 全部の検索が失敗した応答には SEARCH_FAILED_NOTE を、結果が返った検索もある応答には SEARCH_PARTLY_FAILED_NOTE を添える。
SEARCH_FAILED_NOTE = "[Web の検索に失敗したため、この応答は検索の結果に基づいていません]"
SEARCH_PARTLY_FAILED_NOTE = "[一部の Web の検索に失敗したため、この応答は検索できた分の結果だけに基づいています]"


# 応答の最後に AI が付ける会話のタイトルのタグ。タグは本文から除き、タイトルは先頭 TITLE_MAX_LENGTH 文字までにする。
TITLE_OPEN = "<conversation_title>"
TITLE_CLOSE = "</conversation_title>"
TITLE_MAX_LENGTH = 60
TITLE_TAG = re.compile(re.escape(TITLE_OPEN) + "(.*?)" + re.escape(TITLE_CLOSE), re.DOTALL)
# 応答が完成していないので、タグがあってもタイトルを更新しない止まり方。
UNFINISHED_STOPS = frozenset({"max_tokens", "refusal", "pause_turn"})


class Message(TypedDict):
    role: Literal["user", "assistant"]
    content: str


class Unreachable(Exception):
    """AI に繋がらない。"""


class KeyRejected(Unreachable):
    """AI が鍵を受け付けない (401・403)。待っても直らない。"""


class Busy(Unreachable):
    """AI が混んでいる (429・529)。少し待って送り直せば送れる。"""


@dataclass(frozen=True)
class Reply:
    text: str
    # 会話のタイトル。None なら会話の今のタイトルを変えない。
    title: str | None = None


class Responder(Protocol):
    def reply(self, messages: Sequence[Message]) -> Reply:
        """古い順のメッセージ全体を受け取り、応答の全文と会話のタイトルを返す。繋がらなければ Unreachable (またはその下位の型) を送出する。"""

    def reachable(self) -> bool: ...


class Fake:
    def reply(self, messages: Sequence[Message]) -> Reply:
        said = [m["content"] for m in messages if m["role"] == "user"]
        return Reply(f"fake reply #{len(said)}: {said[-1]}", f"fake title #{len(said)}: {said[-1]}")

    def reachable(self) -> bool:
        return True


class FakeDown:
    def reply(self, messages: Sequence[Message]) -> Reply:
        raise Unreachable("AI に繋がりません (CONSOLE_LLM=fake-down)")

    def reachable(self) -> bool:
        return False


def today() -> date:
    """アプリを動かしている手元の今日の日付。"""
    return date.today()


def system_prompt() -> str:
    """送るたびに今日の日付を求めて、要求の最上位の system に入れる短い指示を作る。記録には残さない。"""
    return (
        f"今日の日付は {today().isoformat()} です。日本語で簡潔に答えてください。\n"
        f"回答の最後に、この会話のタイトルを {TITLE_OPEN}…{TITLE_CLOSE} の 1 行で付けてください。"
        "タイトルは、この会話のユーザーの発言だけを材料にし、あなたの応答は材料にしないでください。"
        "日本語で 30 文字程度の、ユーザーの発言の主題を表す名詞句にしてください。"
    )


class Anthropic:
    def __init__(self, model: str) -> None:
        self.model = model

    def reply(self, messages: Sequence[Message]) -> Reply:
        body = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "system": system_prompt(),
            "messages": list(messages),
            "tools": search_tools(self.model),
        }
        # 途中で止まった応答は、返った content をそのまま assistant の発言として足し、同じ要求で続きを取りに行く。
        content: list[dict[str, object]] = []
        for _ in range(1 + PAUSE_CONTINUES):
            answer = call("POST", "/messages", REPLY_TIMEOUT_S, body)
            try:
                data = json.loads(answer)
                part = data["content"]
                text = "".join(block["text"] for block in [*content, *part] if block["type"] == "text")
                found = sources([*content, *part])
                note = search_note([*content, *part])
                stop_reason = data.get("stop_reason")
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                raise Unreachable(f"AI に繋がりません (応答の形が想定外です: {type(e).__name__})") from e
            content.extend(part)
            if stop_reason != "pause_turn":
                break
            body["messages"] = [*body["messages"], {"role": "assistant", "content": part}]
        text, title = titled(text)
        return Reply(
            noted(cited(warned(text, note), found), stop_reason),
            None if stop_reason in UNFINISHED_STOPS else title,
        )

    def reachable(self) -> bool:
        # 一覧ではなく選んだモデルの情報を取る。名前の誤りも送る前に分かり、トークンも使わない。
        try:
            call("GET", "/models/" + urllib.parse.quote(self.model, safe=""), CHECK_TIMEOUT_S)
        except Unreachable:
            return False
        return True


def titled(text: str) -> tuple[str, str | None]:
    """本文から会話のタイトルのタグをすべて除き、(本文, 最後のタグの中身) を返す。

    閉じていないタグは、そこから後ろを本文から除く。タグが無い・最後のタグが閉じていない・中身が空ならタイトルは None。
    """
    titles = TITLE_TAG.findall(text)
    rest = TITLE_TAG.sub("", text)
    unclosed = rest.find(TITLE_OPEN)
    if unclosed >= 0:
        return rest[:unclosed].rstrip(), None
    if not titles:
        return text, None
    return rest.rstrip(), titles[-1].strip()[:TITLE_MAX_LENGTH] or None


def search_tools(model: str) -> list[dict[str, object]]:
    """要求の tools に入れる、モデルに合った版の web search ツール 1 つだけの一覧。"""
    version = SEARCH_TOOL_FILTERING if model in FILTERING_SEARCH_MODELS else SEARCH_TOOL_BASIC
    return [{"type": version, "name": "web_search", "max_uses": SEARCH_MAX_USES}]


def sources(content: list[dict[str, object]]) -> list[tuple[str, str]]:
    """検索を使った応答の出典 (題名, URL) を、最初に現れた順に URL の重複なく返す。検索を使わなかった応答では空。

    text のブロックの citations (web_search_result_location) を使い、1 つも無ければ web_search_tool_result の結果を使う。
    """
    results = [block for block in content if block["type"] == "web_search_tool_result"]
    if not results:
        return []
    citations = [
        citation
        for block in content if block["type"] == "text"
        for citation in block.get("citations") or []
        if citation.get("type") == "web_search_result_location"
    ]
    # 検索が失敗した web_search_tool_result の content は一覧ではなく、エラーの 1 つのオブジェクトになる。
    found = citations or [
        result
        for block in results if isinstance(block.get("content"), list)
        for result in block["content"]
        if result.get("type") == "web_search_result"
    ]
    seen: dict[str, str] = {}
    for source in found:
        url, title = source.get("url"), source.get("title")
        if isinstance(url, str) and url.strip() and url.strip() not in seen:
            # 題名の改行で 1 行 1 つの形が崩れないよう、空白をつめる。
            seen[url.strip()] = " ".join(title.split()) if isinstance(title, str) else ""
    return [(title, url) for url, title in seen.items()]


def search_note(content: list[dict[str, object]]) -> str:
    """検索の結果がエラー (web_search_tool_result_error) だった web_search_tool_result があれば、添える一文を返す。

    結果 (一覧) が返った web_search_tool_result もあれば SEARCH_PARTLY_FAILED_NOTE、無ければ SEARCH_FAILED_NOTE。失敗が無ければ空。
    """
    results = [block.get("content") for block in content if block["type"] == "web_search_tool_result"]
    if not any(isinstance(result, dict) and result.get("type") == "web_search_tool_result_error" for result in results):
        return ""
    if any(isinstance(result, list) for result in results):
        return SEARCH_PARTLY_FAILED_NOTE
    return SEARCH_FAILED_NOTE


def warned(text: str, note: str) -> str:
    """検索が失敗した応答の本文の後に、空行を置いて search_note の一文を添える。一文が空なら本文のまま。"""
    return "\n\n".join(part for part in (text, note) if part)


def cited(text: str, found: Sequence[tuple[str, str]]) -> str:
    """本文の後に空行を置き、出典の欄 (見出しと、1 行に 1 つの「- 題名 (URL)」か題名の無い「- URL」) を添える。出典が無ければ本文のまま。"""
    if not found:
        return text
    lines = [f"- {title} ({url})" if title else f"- {url}" for title, url in found]
    return "\n\n".join(part for part in (text, "\n".join([SOURCES_HEADING, *lines])) if part)


def noted(text: str, stop_reason: object) -> str:
    """途中で切れた・完成しなかった応答には後に、断られた応答には先に、そのことを告げる一文を空行で分けて添える。"""
    if stop_reason == "max_tokens":
        return "\n\n".join(part for part in (text, TRUNCATED_NOTE) if part)
    if stop_reason == "pause_turn":
        return "\n\n".join(part for part in (text, UNFINISHED_NOTE) if part)
    if stop_reason == "refusal":
        return "\n\n".join(part for part in (REFUSED_NOTE, text) if part)
    return text


def call(method: str, path: str, timeout: float, body: object = None) -> bytes:
    """2xx の応答の本文を返す。繋がらなければ Unreachable (またはその下位の型) を送出する。"""
    # 鍵は呼ぶたびに環境変数から読む。例外の文言には鍵を入れない。
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise Unreachable("AI に繋がりません (ANTHROPIC_API_KEY が設定されていません)")
    request = urllib.request.Request(
        API_URL + path,
        method=method,
        data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={"x-api-key": key, "anthropic-version": API_VERSION, "content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except ValueError:
        # http.client はヘッダに使えない文字 (改行、latin-1 の外の文字) を、鍵の全文入りの ValueError で拒む。
        # 鍵が traceback に出ないよう、元の例外はつながない。
        raise Unreachable("AI に繋がりません (ANTHROPIC_API_KEY にヘッダに使えない文字があります)") from None
    except urllib.error.HTTPError as e:
        # urlopen は 2xx 以外を HTTPError (OSError の仲間) として送出する。
        raise refusal(e.code) from e
    except (OSError, http.client.HTTPException) as e:
        raise Unreachable(f"AI に繋がりません ({type(e).__name__}: {e})") from e


def refusal(code: int) -> Unreachable:
    if code in (401, 403):
        return KeyRejected(f"AI が鍵を受け付けません (HTTP {code})")
    if code in (429, 529):
        return Busy(f"AI が混んでいます (HTTP {code})")
    return Unreachable(f"AI に繋がりません (HTTP {code})")


# 応答役をモデルの名前から作る。偽の応答役はモデルを使わない。
RESPONDERS: dict[str, Callable[[str], Responder]] = {
    "fake": lambda model: Fake(),
    "fake-down": lambda model: FakeDown(),
    "anthropic": Anthropic,
}


def responder(llm: str, model: str) -> Responder:
    """CONSOLE_LLM と CONSOLE_MODEL の値 (config.Config.llm・model) に対応する応答役を返す。"""
    return RESPONDERS[llm](model)
