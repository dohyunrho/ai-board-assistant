"""Agent 루프 테스트. LLM은 미리 정한 답을 차례로 돌려주는 가짜, MCP도 가짜로 바꿔 끼운다.

과제 9절 Agent 필수 항목을 하나씩 확인한다:
분류 / 최소 1회 tool 호출 / 최대 반복 / 같은 호출 반복 방지 / 실패 이유 반영 / 사용한 tool 목록 / 실행 로그
"""
import json
from types import SimpleNamespace

import pytest

import llm
from agent import runner
from agent.mcp_client import MCPUnavailable


# ---------- 가짜 LLM, 가짜 MCP ----------

def say(text):
    """tool 호출 없는 답"""
    return {"content": text}


def calls(*items):
    """tool 호출 요청. items: (이름, 입력 dict 또는 문자열)"""
    return {"content": None, "tool_calls": [
        {"id": f"call_{i}", "type": "function",
         "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)}}
        for i, (name, args) in enumerate(items)]}


class ScriptedLLM:
    """분류 답 1개 + 루프 답들을 차례로 돌려준다. 받은 인자는 self.requests에 모은다."""

    def __init__(self, kind, *replies, reason="테스트"):
        self.queue = [{"content": json.dumps({"type": kind, "reason": reason})}, *replies]
        self.requests = []

    def __call__(self, messages, **kwargs):
        self.requests.append({"messages": [dict(m) for m in messages], **kwargs})
        if not self.queue:
            raise AssertionError("LLM이 예상보다 많이 불렸습니다")
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        message = {"role": "assistant", **item}
        return SimpleNamespace(message=message, text=item.get("content") or "", tool_calls=item.get("tool_calls") or [],
                               model="fake-model")


class FakeMCP:
    def __init__(self, results=None):
        self.results = results or {}   # tool 이름 → (is_error, dict) 또는 함수(arguments)
        self.calls = []

    def list_tools(self):
        return [{"name": n, "description": f"{n} 설명", "input_schema": {"type": "object", "title": "x", "properties": {}}}
                for n in runner.ALL_TOOLS]

    def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        result = self.results.get(name, (False, {"ok": True, "tool": name}))
        if callable(result):
            result = result(arguments)
        is_error, data = result
        return is_error, json.dumps(data, ensure_ascii=False)


@pytest.fixture
def run_log(tmp_path, monkeypatch):
    path = tmp_path / "agent_runs.jsonl"
    monkeypatch.setattr(runner, "RUN_LOG", path)
    return path


def use_llm(monkeypatch, script):
    monkeypatch.setattr(llm, "chat", script)
    return script


# ---------- 통합 시나리오 흐름 ----------

def test_integration_flow(monkeypatch, run_log):
    id1, id2 = "a" * 24, "b" * 24
    dup = {
        "verdict": "duplicate",
        "message": "거의 같은 글",
        "candidates": [
            {"post_id": id1, "title": "팽이 글 1", "score": 0.89, "level": "duplicate"},
            {"post_id": id2, "title": "팽이 글 2", "score": 0.84, "level": "duplicate"},
        ],
    }
    posts = {
        id1: {"id": id1, "title": "팽이 글 1", "body": "본문 1", "author": "user1", "tags": ["인셉션"], "comments": [{"body": "댓글 1"}]},
        id2: {"id": id2, "title": "팽이 글 2", "body": "본문 2", "author": "user2", "tags": ["결말해석"], "comments": []},
    }
    mcp = FakeMCP({
        "detect_duplicate": (False, dup),
        "get_post": lambda args: (False, posts[args["post_id"]]),
        "suggest_tags": (False, {"tags": ["결말해석", "인셉션"]}),
        "create_post_draft": (False, {"title": "인셉션 팽이, 어떻게 보셨나요?", "body": "...", "tags": [], "saved": False}),
    })
    script = use_llm(monkeypatch, ScriptedLLM(
        "duplicate_check",
        calls(("detect_duplicate", {"title": "팽이"}), ("suggest_tags", {"title": "팽이"}), ("create_post_draft", {"request": "팽이"})),
        calls(("get_post", {"post_id": id1}), ("get_post", {"post_id": id2})),
        say("거의 같은 글이 있어 댓글로 묻기를 권합니다."),
    ))
    out = runner.run("이 질문 올려도 될까요?", draft={"title": "팽이 멈춘 건가요?", "body": "헷갈려요"}, mcp=mcp)

    assert out["status"] == "ok" and out["type"] == "duplicate_check" and out["type_label"] == "중복 글 확인"
    assert [t["name"] for t in out["used_tools"]] == ["detect_duplicate", "suggest_tags", "create_post_draft", "get_post"]
    assert out["used_tools"][3]["calls"] == 2
    assert out["artifacts"]["detect_duplicate"]["verdict"] == "duplicate"
    assert [p["id"] for p in out["artifacts"]["fetched_posts"]] == [id1, id2]
    assert out["llm_calls"] == 4 and out["stopped_reason"] == "answered"
    assert "[사용한 tool] detect_duplicate, suggest_tags, create_post_draft, get_post ×2" in out["final_answer"]
    # 작성 중인 글이 LLM에 전달되고, 그 유형의 tool과 get_post 안내를 보여 준다
    loop_request = script.requests[1]
    assert "get_post" in loop_request["messages"][0]["content"]
    assert "<작성 중인 글>" in loop_request["messages"][1]["content"]
    offered = {f["function"]["name"] for f in loop_request["tools"]}
    assert offered == set(runner.TYPES["duplicate_check"]["tools"])
    # 실행 로그 한 줄
    entry = json.loads(run_log.read_text(encoding="utf-8"))
    assert entry["type"] == "duplicate_check" and len(entry["steps"]) == 5 and entry["draft"]["title"] == "팽이 멈춘 건가요?"


def test_function_specs_drop_schema_titles_but_keep_title_argument():
    tools = [{"name": "suggest_tags", "description": " 태그 ", "input_schema": {
        "type": "object", "title": "suggest_tagsArguments",
        "properties": {"title": {"type": "string", "title": "Title", "description": "글 제목"}}}}]
    spec = runner.to_function_specs(tools, {"suggest_tags"})[0]["function"]
    assert spec["parameters"] == {"type": "object", "properties": {"title": {"type": "string", "description": "글 제목"}}}
    assert spec["description"] == "태그"


# ---------- 분류 ----------

def test_bad_classification_falls_back_to_other(monkeypatch, run_log):
    script = ScriptedLLM("x", calls(("search_posts", {})), say("답"))
    script.queue[0] = {"content": "분류를 못 하겠어요"}
    use_llm(monkeypatch, script)
    out = runner.run("안녕", mcp=FakeMCP())
    assert out["type"] == "other"
    assert {f["function"]["name"] for f in script.requests[1]["tools"]} == set(runner.ALL_TOOLS)


# ---------- 최소 1회 tool 호출 ----------

def test_first_step_requires_a_tool(monkeypatch, run_log):
    script = use_llm(monkeypatch, ScriptedLLM(
        "board_qa",
        say("바로 답할게요"),                       # required를 무시하고 바로 답함 → 한 번 더 요청
        calls(("ask_board", {"question": "q"})),
        say("게시판 근거로 답합니다"),
    ))
    out = runner.run("인셉션 결말?", mcp=FakeMCP())
    assert script.requests[1]["tool_choice"] == "required"
    assert script.requests[2]["tool_choice"] == "required"
    assert script.requests[2]["messages"][-2]["role"] == "assistant"
    assert script.requests[2]["messages"][-1]["role"] == "user"
    assert "tool을 하나 이상" in script.requests[2]["messages"][-1]["content"]
    assert [s["tool"] for s in out["steps"]] == ["ask_board"]
    assert out["answer"] == "게시판 근거로 답합니다"


def test_duplicate_check_edit_mode_includes_post_id_guidance(monkeypatch, run_log):
    edit_id = "b" * 24
    mcp = FakeMCP({"detect_duplicate": (False, {"verdict": "new", "message": "없음", "candidates": []})})
    script = use_llm(monkeypatch, ScriptedLLM(
        "duplicate_check",
        calls(("detect_duplicate", {"title": "수정 중", "exclude_post_id": edit_id})),
        say("비슷한 글이 없습니다."),
    ))
    out = runner.run("점검해줘", draft={"title": "수정 중", "body": "본문"}, post_id=edit_id, mcp=mcp)
    assert out["status"] == "ok"
    assert "exclude_post_id" in script.requests[1]["messages"][0]["content"]
    assert f"post_id: {edit_id}" in script.requests[1]["messages"][1]["content"]
    assert mcp.calls[0] == ("detect_duplicate", {"title": "수정 중", "exclude_post_id": edit_id})


def test_board_qa_can_answer_movie_plot_via_tmdb_without_posts(monkeypatch, run_log):
    mcp = FakeMCP({
        "get_movie_info": (False, {
            "tmdb_id": 157336, "title": "인터스텔라", "release_date": "2014-11-06",
            "overview": "우주 탐험을 떠나는 이야기", "board_post_count": 0,
        }),
    })
    script = use_llm(monkeypatch, ScriptedLLM(
        "board_qa",
        calls(("get_movie_info", {"title": "인터스텔라"})),
        say("게시판에는 아직 관련 글이 없지만, TMDB 기준 줄거리는 우주 탐험을 떠나는 이야기입니다."),
    ))
    out = runner.run("인터스텔라 줄거리 알려줘", mcp=mcp)
    assert out["status"] == "ok"
    assert "줄거리" in script.requests[1]["messages"][0]["content"]
    assert "get_movie_info" in script.requests[1]["messages"][0]["content"]
    assert out["artifacts"]["get_movie_info"]["tmdb_id"] == 157336
    assert out["artifacts"]["get_movie_info"]["board_post_count"] == 0


# ---------- 같은 호출 반복 방지 ----------

def test_same_tool_same_input_is_not_run_twice(monkeypatch, run_log):
    mcp = FakeMCP()
    use_llm(monkeypatch, ScriptedLLM(
        "weekly_report",
        calls(("search_posts", {"days": 7, "limit": 10})),
        calls(("search_posts", {"limit": 10, "days": 7}), ("search_posts", {"days": 30})),  # 키 순서만 다른 같은 호출 + 다른 호출
        say("정리했습니다"),
    ))
    out = runner.run("이번 주 주제", mcp=mcp)
    assert mcp.calls == [("search_posts", {"days": 7, "limit": 10}), ("search_posts", {"days": 30})]
    assert [s["status"] for s in out["steps"]] == ["ok", "blocked_duplicate", "ok"]
    assert out["blocked_duplicates"] == 1
    assert out["used_tools"] == [{"name": "search_posts", "calls": 2, "ok": 2, "errors": 0}]


def test_same_tool_different_inputs_run_in_one_step(monkeypatch, run_log):
    mcp = FakeMCP()
    use_llm(monkeypatch, ScriptedLLM(
        "weekly_report",
        calls(*[("search_posts", {"movie_id": m}) for m in (1, 2, 3, 4, 5)]),   # 기능 C: 상영작마다 검색
        say("비교했습니다"),
    ))
    out = runner.run("상영작 반응", mcp=mcp)
    assert len(mcp.calls) == 5 and {s["step"] for s in out["steps"]} == {1}


def test_too_many_calls_in_one_step(monkeypatch, run_log):
    mcp = FakeMCP()
    use_llm(monkeypatch, ScriptedLLM("weekly_report", calls(*[("search_posts", {"movie_id": m}) for m in range(1, 9)]), say("끝")))
    out = runner.run("상영작 반응", mcp=mcp)
    assert len(mcp.calls) == runner.MAX_CALLS_PER_STEP
    assert [s["status"] for s in out["steps"]].count("skipped") == 8 - runner.MAX_CALLS_PER_STEP


# ---------- 최대 반복 ----------

def test_stops_at_max_steps_and_answers_without_tools(monkeypatch, run_log):
    mcp = FakeMCP()
    loop = [calls(("search_posts", {"keyword": f"k{i}"})) for i in range(runner.MAX_STEPS)]
    script = use_llm(monkeypatch, ScriptedLLM("board_qa", *loop, say("지금까지 찾은 것으로 답합니다")))
    out = runner.run("계속 찾아줘", mcp=mcp)
    assert len(mcp.calls) == runner.MAX_STEPS
    assert out["stopped_reason"] == "max_steps"
    assert script.requests[-1]["tool_choice"] == "none"          # 마지막 한 번은 tool을 못 부르게
    assert any(f["code"] == "max_steps" for f in out["failures"])
    assert "반복 한도" in out["final_answer"]


# ---------- 실패 이유 반영 ----------

def test_tool_failure_goes_to_llm_and_final_answer(monkeypatch, run_log):
    mcp = FakeMCP({"get_now_playing": (True, {"error": {"code": "tmdb_timeout", "message": "TMDB 응답이 너무 늦습니다."}})})
    script = use_llm(monkeypatch, ScriptedLLM(
        "weekly_report",
        calls(("get_now_playing", {"limit": 5}), ("search_posts", {"days": 7})),
        say("상영작 정보는 가져오지 못했고, 게시판 글로만 답합니다."),
    ))
    out = runner.run("요즘 상영작 반응", mcp=mcp)
    tool_messages = [m for m in script.requests[2]["messages"] if m["role"] == "tool"]
    assert "tmdb_timeout" in tool_messages[0]["content"]          # LLM이 오류를 읽는다
    assert out["failures"] == [{"step": 1, "tool": "get_now_playing", "code": "tmdb_timeout", "message": "TMDB 응답이 너무 늦습니다."}]
    assert "get_now_playing: TMDB 응답이 너무 늦습니다." in out["final_answer"]
    assert "get_now_playing (실패)" in out["final_answer"]
    assert out["status"] == "ok"


def test_mcp_disconnect_during_call_is_a_tool_failure(monkeypatch, run_log):
    def broken(arguments):
        raise MCPUnavailable("MCP 서버가 90초 안에 응답하지 않았습니다.")
    use_llm(monkeypatch, ScriptedLLM("board_qa", calls(("ask_board", {"question": "q"})), say("확인하지 못했습니다")))
    out = runner.run("질문", mcp=FakeMCP({"ask_board": broken}))
    assert out["failures"][0]["code"] == "mcp_unavailable"


def test_bad_arguments_and_disallowed_tool_are_not_run(monkeypatch, run_log):
    mcp = FakeMCP()
    use_llm(monkeypatch, ScriptedLLM(
        "comment_summary",
        calls(("get_post", "{이건 JSON이 아님"), ("get_now_playing", {})),   # get_now_playing은 댓글 요약 유형의 tool이 아니다
        say("다시 해 볼게요"),
    ))
    out = runner.run("댓글 요약", mcp=mcp)
    assert mcp.calls == []
    assert [f["code"] for f in out["failures"]] == ["invalid_arguments", "tool_not_allowed"]
    assert out["used_tools"] == []


def test_llm_failure_stops_with_reason(monkeypatch, run_log):
    use_llm(monkeypatch, ScriptedLLM(
        "weekly_report",
        calls(("search_posts", {"days": 7})),
        llm.LLMError("모든 LLM 호출이 실패했습니다 (deepinfra: 응답 시간 초과, groq: 호출 한도 초과(429))"),
    ))
    out = runner.run("이번 주 주제", mcp=FakeMCP())
    assert out["status"] == "failed" and out["stopped_reason"] == "llm_error"
    assert out["used_tools"][0]["name"] == "search_posts"           # 그때까지 실행한 tool은 남는다
    assert "groq: 호출 한도 초과(429)" in out["final_answer"]
    assert json.loads(run_log.read_text(encoding="utf-8"))["status"] == "failed"


def test_mcp_server_unavailable_raises(monkeypatch, run_log):
    class Down(FakeMCP):
        def list_tools(self):
            raise MCPUnavailable("MCP 서버에 연결하지 못했습니다")
    with pytest.raises(runner.AgentError):
        runner.run("아무거나", mcp=Down())


# ---------- API ----------

@pytest.fixture
def client():
    from app import create_app
    return create_app().test_client()


@pytest.mark.parametrize("body", [
    None, {"request": ""}, {"request": "x" * 501}, {"request": 3},
    {"request": "점검", "draft": "글"}, {"request": "점검", "draft": {"title": "", "body": "  "}},
    {"request": "요약", "post_id": "abc"},
])
def test_api_validation(client, body):
    res = client.post("/api/agent/run", json=body) if body is not None else client.post("/api/agent/run", data="x")
    assert res.status_code == 400
    assert res.get_json()["error"]["code"] in ("validation_error", "invalid_json")


def test_api_passes_draft_and_post_id(client, monkeypatch):
    seen = {}
    def fake_run(text, draft=None, post_id=None):
        seen.update(text=text, draft=draft, post_id=post_id)
        return {"status": "ok", "answer": "ok"}
    monkeypatch.setattr(runner, "run", fake_run)
    res = client.post("/api/agent/run", json={"request": " 점검 ", "draft": {"title": " 제목 "}, "post_id": "a" * 24})
    assert res.status_code == 200
    assert seen == {"text": "점검", "draft": {"title": "제목", "body": ""}, "post_id": "a" * 24}


def test_api_mcp_unavailable(client, monkeypatch):
    def down(*args, **kwargs):
        raise runner.AgentError("연결 실패")
    monkeypatch.setattr(runner, "run", down)
    res = client.post("/api/agent/run", json={"request": "점검"})
    assert res.status_code == 503 and res.get_json()["error"]["code"] == "mcp_unavailable"
