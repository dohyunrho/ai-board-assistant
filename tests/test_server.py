"""서버 공통 동작: tool 목록, 없는 tool, 예상하지 못한 오류, 호출 로그."""
import asyncio

from mcp import Client

from mcp_server import board_tools
from mcp_server.server import mcp
from tests.conftest import call, read_log

EXPECTED = {"search_posts", "get_post", "ask_board", "summarize_thread", "suggest_tags", "detect_duplicate",
            "create_post_draft", "get_movie_info", "get_now_playing"}


def test_list_tools_has_descriptions_and_schemas():
    async def run():
        async with Client(mcp) as client:
            return (await client.list_tools()).tools
    tools = {t.name: t for t in asyncio.run(run())}
    assert set(tools) == EXPECTED
    for t in tools.values():
        assert t.description and t.input_schema["type"] == "object"
        for prop in t.input_schema["properties"].values():
            assert prop.get("description"), f"{t.name}의 인자에 설명이 없습니다"


def test_unknown_tool():
    err, data = call("delete_all_posts", {})
    assert err and data["error"]["code"] == "unknown_tool"


def test_unexpected_error_hides_details(monkeypatch):
    def crash(query, k):
        raise ValueError("내부 경로 C:/secret/chroma")
    monkeypatch.setattr(board_tools.index, "search", crash)
    err, data = call("detect_duplicate", {"title": "팽이"})
    assert err and data["error"]["code"] == "internal_error"
    assert "secret" not in data["error"]["message"]


def test_every_call_is_logged(mongo, tool_log):
    call("search_posts", {"keyword": "팽이"})
    call("search_posts", {"days": 0})           # SDK 스키마 검증에서 막힌 호출도
    call("get_post", {"post_id": "0" * 24})     # tool 안에서 실패한 호출도
    ok, schema_fail, not_found = read_log(tool_log)
    assert ok["tool"] == "search_posts" and ok["ok"] is True
    assert ok["input"] == {"keyword": "팽이"} and ok["result"]["total"] == 1
    assert schema_fail["ok"] is False and schema_fail["error"]["code"] == "validation_error"
    assert not_found["error"]["code"] == "post_not_found"
    assert all(isinstance(e["latency_ms"], int) and e["time"] for e in (ok, schema_fail, not_found))


def test_log_truncates_long_input(tool_log, fake_llm):
    fake_llm.reply = {"title": "t", "body": "b", "tags": []}
    call("create_post_draft", {"request": "가" * 1500})
    entry = read_log(tool_log)[0]
    assert len(entry["input"]["request"]) < 300 and "1500자" in entry["input"]["request"]
