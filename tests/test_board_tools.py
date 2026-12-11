"""게시판 tool 6개: tool마다 정상 호출, 입력 오류, 외부(LLM·검색) 실패를 확인한다."""
import pytest

import llm
from mcp_server import board_tools
from rag.index import RagIndexError
from tests.conftest import POST_A, POST_B, POST_C, call


# ---------- search_posts ----------

def test_search_posts_keyword_matches_title_body_and_comments(mongo):
    err, data = call("search_posts", {"keyword": "팽이"})
    assert not err
    assert [p["id"] for p in data["posts"]] == [str(POST_A)]
    assert data["posts"][0]["snippet"].startswith("마지막 장면")
    err, data = call("search_posts", {"keyword": "아이들 옷"})  # 댓글에만 있는 말
    assert [p["id"] for p in data["posts"]] == [str(POST_A)]


def test_search_posts_filters_and_top_tags(mongo):
    err, data = call("search_posts", {"movie_id": 27205})
    assert data["total"] == 2
    assert [p["id"] for p in data["posts"]] == [str(POST_C), str(POST_A)]  # 최신순
    assert data["top_tags"][0] == {"tag": "질문", "count": 2}

    err, data = call("search_posts", {"days": 7})
    assert {p["id"] for p in data["posts"]} == {str(POST_A), str(POST_C)}  # 40일 전 글은 빠진다

    err, data = call("search_posts", {"tag": "#관람후기"})  # 앞의 #은 떼고 찾는다
    assert [p["id"] for p in data["posts"]] == [str(POST_B)]


def test_search_posts_multiple_words_must_all_match(mongo):
    err, data = call("search_posts", {"keyword": "인셉션 팽이"})   # 두 단어가 붙어 있지 않아도 둘 다 있으면 찾는다
    assert [p["id"] for p in data["posts"]] == [str(POST_A)]
    err, data = call("search_posts", {"keyword": "인셉션 계단"})   # 한 단어라도 없으면 빠진다
    assert data["total"] == 0


def test_search_posts_keyword_is_not_a_regex(mongo):
    err, data = call("search_posts", {"keyword": ".*"})  # 정규식이 아니라 글자 그대로 찾는다
    assert not err and data["total"] == 0


@pytest.mark.parametrize("args", [{"days": 0}, {"limit": 31}, {"movie_id": -1}, {"keyword": "x" * 51}, {"limit": "많이"}])
def test_search_posts_rejects_bad_input(args):
    err, data = call("search_posts", args)
    assert err
    assert data["error"]["code"] == "validation_error"


# ---------- get_post ----------

def test_get_post_returns_body_and_comments(mongo):
    err, data = call("get_post", {"post_id": str(POST_A)})
    assert not err
    assert data["title"] == "인셉션 엔딩 팽이 멈춘 건가요?"
    assert len(data["comments"]) == 2
    assert "password_hash" not in str(data)


@pytest.mark.parametrize("post_id, code", [("abc", "validation_error"), ("0" * 24, "post_not_found")])
def test_get_post_errors(mongo, post_id, code):
    err, data = call("get_post", {"post_id": post_id})
    assert err and data["error"]["code"] == code


# ---------- summarize_thread ----------

def test_summarize_thread(mongo, fake_llm):
    fake_llm.reply = {"summary": "결말 해석 토론", "points": ["현실설", "꿈설"], "consensus": "갈림"}
    err, data = call("summarize_thread", {"post_id": str(POST_A)})
    assert not err
    assert data["summary"] == "결말 해석 토론" and data["points"] == ["현실설", "꿈설"]
    assert data["comment_count"] == 2
    prompt = fake_llm.calls[0][1]["content"]
    assert "아이들 옷이 같아서" in prompt  # 댓글이 LLM에 전달된다


def test_summarize_thread_not_found_does_not_call_llm(mongo, fake_llm):
    err, data = call("summarize_thread", {"post_id": "0" * 24})
    assert err and data["error"]["code"] == "post_not_found"
    assert fake_llm.calls == []


def test_summarize_thread_llm_failure(mongo, fake_llm):
    fake_llm.error = llm.LLMError("deepinfra: timeout; groq: 429")
    err, data = call("summarize_thread", {"post_id": str(POST_A)})
    assert err and data["error"]["code"] == "llm_unavailable"
    assert "groq: 429" in data["error"]["message"]  # 실패 이유가 그대로 전달된다


def test_summarize_thread_bad_llm_output(mongo, fake_llm):
    fake_llm.reply = "요약하면 이렇습니다"  # JSON이 아님
    err, data = call("summarize_thread", {"post_id": str(POST_A)})
    assert err and data["error"]["code"] == "llm_bad_output"
    fake_llm.reply = {"summary": "요약만 있음"}
    err, data = call("summarize_thread", {"post_id": str(POST_A)})
    assert err and "points" in data["error"]["message"]


# ---------- suggest_tags ----------

def test_suggest_tags_marks_existing_and_new(mongo, fake_llm):
    fake_llm.reply = {"tags": ["#결말해석", "인셉션", "결말해석", "", 3, "아주아주아주아주아주아주긴태그이름입니다다"]}
    err, data = call("suggest_tags", {"title": "인셉션 결말 질문", "max_tags": 3})
    assert not err
    assert data["tags"] == ["결말해석", "인셉션"]  # #, 중복, 빈 값, 숫자, 너무 긴 태그는 정리된다
    assert data["existing"] == ["결말해석"] and data["new"] == ["인셉션"]
    assert "OST" in fake_llm.calls[0][0]["content"]  # 게시판의 기존 태그를 프롬프트에 넣는다


def test_suggest_tags_errors(mongo, fake_llm):
    err, data = call("suggest_tags", {"title": "   "})
    assert err and data["error"]["code"] == "validation_error"
    err, data = call("suggest_tags", {"title": "제목", "max_tags": 9})
    assert err and data["error"]["code"] == "validation_error"
    fake_llm.reply = {"tags": []}
    err, data = call("suggest_tags", {"title": "제목"})
    assert err and data["error"]["code"] == "llm_bad_output"


# ---------- detect_duplicate ----------

def hit(post_id, score, title="글"):
    return {"post_id": str(post_id), "title": title, "movie_title": "인셉션", "score": score}


@pytest.mark.parametrize("scores, verdict", [((0.87, 0.7), "duplicate"), ((0.75, 0.62), "related"), ((0.55, 0.4), "new")])
def test_detect_duplicate_verdicts(monkeypatch, scores, verdict):
    hits = [hit(POST_A, scores[0]), hit(POST_A, 0.3), hit(POST_C, scores[1])]  # 같은 글 조각 여러 개
    monkeypatch.setattr(board_tools.index, "search", lambda query, k: hits)
    err, data = call("detect_duplicate", {"title": "팽이 질문"})
    assert not err and data["verdict"] == verdict
    ids = [c["post_id"] for c in data["candidates"]]
    assert len(ids) == len(set(ids))  # 글마다 한 번만
    assert all(c["score"] >= 0.6 for c in data["candidates"])


def test_detect_duplicate_excludes_own_post(monkeypatch):
    monkeypatch.setattr(board_tools.index, "search", lambda query, k: [hit(POST_A, 0.99), hit(POST_C, 0.7)])
    err, data = call("detect_duplicate", {"title": "팽이", "exclude_post_id": str(POST_A)})
    assert data["verdict"] == "related" and data["candidates"][0]["post_id"] == str(POST_C)


def test_detect_duplicate_errors(monkeypatch):
    err, data = call("detect_duplicate", {"title": ""})
    assert err and data["error"]["code"] == "validation_error"

    def broken(query, k):
        raise RagIndexError("검색 인덱스가 비어 있습니다.")
    monkeypatch.setattr(board_tools.index, "search", broken)
    err, data = call("detect_duplicate", {"title": "팽이"})
    assert err and data["error"]["code"] == "index_not_ready"


# ---------- create_post_draft ----------

def test_create_post_draft_does_not_save(mongo, fake_llm):
    before = mongo.count_documents({})
    fake_llm.reply = {"title": "인셉션 팽이 해석", "body": "팽이가 멈췄을까요?", "tags": ["인셉션", "#질문"]}
    err, data = call("create_post_draft", {"request": "인셉션 팽이 물어보고 싶어", "movie_title": "인셉션"})
    assert not err
    assert data["saved"] is False and data["tags"] == ["인셉션", "질문"]
    assert mongo.count_documents({}) == before


def test_create_post_draft_errors(fake_llm):
    err, data = call("create_post_draft", {"request": "  "})
    assert err and data["error"]["code"] == "validation_error"
    fake_llm.reply = {"title": "", "body": "본문", "tags": []}
    err, data = call("create_post_draft", {"request": "글 써줘"})
    assert err and data["error"]["code"] == "llm_bad_output"
    fake_llm.error = llm.LLMError("모두 실패")
    err, data = call("create_post_draft", {"request": "글 써줘"})
    assert err and data["error"]["code"] == "llm_unavailable"


# ---------- ask_board (Day 5: Day 3 RAG를 tool로) ----------

def test_ask_board_returns_answer_and_sources(monkeypatch):
    seen = {}
    def fake_answer(question, movie_id=None):
        seen.update(question=question, movie_id=movie_id)
        return {"question": question, "answer": "현실이라는 의견이 많습니다 [1]", "insufficient": False,
                "sources": [{"number": 1, "post_id": str(POST_A), "title": "팽이 글", "movie": None,
                             "created_at": "2026-12-01T00:00:00", "score": 0.81234, "cited": True}]}
    monkeypatch.setattr(board_tools.rag_answer, "answer", fake_answer)
    err, data = call("ask_board", {"question": "  인셉션   팽이  ", "movie_id": 27205})
    assert not err
    assert seen == {"question": "인셉션 팽이", "movie_id": 27205}      # 공백 정리
    assert data["sources"] == [{"number": 1, "post_id": str(POST_A), "title": "팽이 글", "score": 0.812, "cited": True}]


def test_ask_board_errors(monkeypatch):
    err, data = call("ask_board", {"question": " "})
    assert err and data["error"]["code"] == "validation_error"
    err, data = call("ask_board", {"question": "x" * 301})
    assert err and data["error"]["code"] == "validation_error"

    def no_index(question, movie_id=None):
        raise RagIndexError("색인이 비어 있습니다.")
    monkeypatch.setattr(board_tools.rag_answer, "answer", no_index)
    err, data = call("ask_board", {"question": "팽이"})
    assert err and data["error"]["code"] == "index_not_ready"

    def llm_down(question, movie_id=None):
        raise llm.LLMError("모두 실패")
    monkeypatch.setattr(board_tools.rag_answer, "answer", llm_down)
    err, data = call("ask_board", {"question": "팽이"})
    assert err and data["error"]["code"] == "llm_unavailable"
