"""MCP tool 테스트 준비물.

- MongoDB: 진짜 게시판 DB(ai_board)가 아니라 테스트 전용 DB(ai_board_mcptest)를 쓰고, 끝나면 지운다.
  MongoDB가 꺼져 있으면 DB가 필요한 테스트는 건너뛴다(skip).
- LLM, TMDB, 임베딩 검색: 진짜로 부르지 않고 가짜(fake)로 바꿔 끼운다. 그래서 테스트는 키 없이,
  네트워크 없이, 매번 같은 결과로 빠르게 돈다. 실패 상황(시간 초과, 모든 제공자 실패)도 마음대로 만들 수 있다.
- 호출 로그: logs/mcp_tools.jsonl 대신 임시 폴더에 쓴다.
"""
import asyncio
import json
import os
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

os.environ["MONGO_DB"] = "ai_board_mcptest"  # db.get_db()가 부를 때마다 이 값을 읽는다

from bson import ObjectId  # noqa: E402
from mcp import Client  # noqa: E402

import db  # noqa: E402
from mcp_server import common  # noqa: E402
from mcp_server.server import mcp  # noqa: E402

NOW = datetime.now().replace(microsecond=0)
POST_A = ObjectId()  # 인셉션 결말 질문, 댓글 2개, 3일 전
POST_B = ObjectId()  # 기생충 리뷰, 댓글 없음, 40일 전
POST_C = ObjectId()  # 인셉션 OST, 댓글 1개, 1일 전


@pytest.fixture(scope="session")
def mongo():
    try:
        db.get_db().client.admin.command("ping")
    except Exception as err:  # noqa: BLE001
        pytest.skip(f"MongoDB에 연결할 수 없어 DB 테스트를 건너뜁니다: {err}")
    col = db.posts_collection()
    col.delete_many({})
    col.insert_many([
        {"_id": POST_A, "title": "인셉션 엔딩 팽이 멈춘 건가요?", "body": "마지막 장면에서 팽이가 흔들리다 끝나요. 꿈인가요 현실인가요?",
         "author": "질문자", "tags": ["결말해석", "질문"], "movie": {"tmdb_id": 27205, "title": "인셉션"},
         "created_at": NOW - timedelta(days=3), "updated_at": None,
         "comments": [{"_id": ObjectId(), "author": "a", "body": "흔들렸으니 현실이라고 봐요", "created_at": NOW},
                      {"_id": ObjectId(), "author": "b", "body": "아이들 옷이 같아서 꿈 같아요", "created_at": NOW}]},
        {"_id": POST_B, "title": "기생충 다시 보니 계단이 계속 나오네요", "body": "계단으로 위아래를 보여주는 연출이 좋았습니다.",
         "author": "리뷰어", "tags": ["관람후기"], "movie": {"tmdb_id": 496243, "title": "기생충"},
         "created_at": NOW - timedelta(days=40), "updated_at": None, "comments": []},
        {"_id": POST_C, "title": "인셉션 OST Time 들을 때마다 소름", "body": "한스 짐머 음악 이야기 해요.",
         "author": "음악팬", "tags": ["OST", "질문"], "movie": {"tmdb_id": 27205, "title": "인셉션"},
         "created_at": NOW - timedelta(days=1), "updated_at": None,
         "comments": [{"_id": ObjectId(), "author": "c", "body": "저도요", "created_at": NOW}]},
    ])
    yield col
    db.get_db().client.drop_database("ai_board_mcptest")


@pytest.fixture(autouse=True)
def tool_log(tmp_path, monkeypatch):
    path = tmp_path / "mcp_tools.jsonl"
    monkeypatch.setattr(common, "TOOL_LOG", path)
    return path


@pytest.fixture
def fake_llm(monkeypatch):
    """llm.chat을 가짜로 바꾼다. fake_llm.reply에 넣은 값(dict는 JSON 문자열로)을 답으로 돌려준다.
    fake_llm.error에 예외를 넣으면 그 예외를 던진다. 받은 메시지는 fake_llm.calls에 쌓인다."""
    state = SimpleNamespace(reply={}, error=None, calls=[])

    def chat(messages, **kwargs):
        state.calls.append(messages)
        if state.error:
            raise state.error
        text = state.reply if isinstance(state.reply, str) else json.dumps(state.reply, ensure_ascii=False)
        return SimpleNamespace(text=text, model="fake-model")

    monkeypatch.setattr(common.llm, "chat", chat)
    return state


def call(name, arguments=None):
    """MCP 클라이언트로 tool을 부르고 (isError, JSON 결과)를 돌려준다.
    Client(mcp)는 서버 객체를 같은 프로세스 안에서 바로 연결한다(하위 프로세스를 띄우지 않는다)."""
    async def run():
        async with Client(mcp) as client:
            result = await client.call_tool(name, arguments or {})
            return result.is_error, json.loads(result.content[0].text)
    return asyncio.run(run())


def read_log(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
