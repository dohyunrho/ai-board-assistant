"""핵심 모듈 단위 테스트: rag(청킹·답변), tmdb(인증·캐시·예정작), llm(폴백·쿨다운·캐시), mcp_client(세대 가드), run(PORT)."""
import json
import time
from datetime import date, timedelta
from types import SimpleNamespace

import openai
import pytest

import llm
import tmdb
from agent.mcp_client import MCPConnection
from rag import answer as rag_answer
from rag import documents


# ---------- rag/documents.py ----------

def test_split_body_never_exceeds_chunk_size_with_overlap():
    sentences = [f"문장번호{i} " + ("가나다라마바사아자차 " * 12) + "." for i in range(6)]
    chunks = documents.split_body(" ".join(sentences), size=200, overlap=60)
    assert len(chunks) >= 3
    assert all(len(c) <= 200 for c in chunks)


def test_split_comments_preserves_long_comment_over_chunk_size():
    long_body = ("첫부분 " + "내용 " * 150) + "끝부분마커"
    post = {
        "id": "p1",
        "title": "제목",
        "body": "짧은 본문",
        "author": "작성자",
        "tags": [],
        "created_at": "2026-12-11T10:00:00",
        "comments": [{"author": "댓글러", "body": long_body}],
    }
    chunks = documents.split_comments(post, size=200)
    assert len(chunks) >= 2
    assert all(len(c) <= 200 for c in chunks)
    joined = " ".join(chunks)
    assert "첫부분" in joined and "끝부분마커" in joined


def test_post_to_chunks_handles_missing_created_at():
    post = {
        "id": "p1",
        "title": "제목",
        "body": "본문",
        "author": "익명",
        "tags": ["질문"],
        "created_at": None,
        "comments": [],
    }
    chunks = documents.post_to_chunks(post)
    assert len(chunks) == 1
    assert chunks[0]["metadata"]["created_at"] == ""


# ---------- rag/answer.py ----------

def test_parse_citations_normalizes_and_drops_out_of_range():
    text, cited, invalid = rag_answer.parse_citations("근거【1, 2】와 지어낸[5] 출처 [2].", count=2)
    assert text == "근거[1][2]와 지어낸 출처 [2]."
    assert cited == {1, 2}
    assert invalid == [5]


def test_rag_answer_skips_llm_when_all_below_threshold(monkeypatch, tmp_path):
    monkeypatch.setattr(rag_answer, "ANSWER_LOG", tmp_path / "rag_answers.jsonl")
    monkeypatch.setattr(rag_answer.index, "search", lambda q, k, where=None: [
        {"post_id": "p1", "title": "무관", "score": 0.4, "movie_title": "", "movie_id": 0,
         "created_at": "2026-12-01T00:00:00", "chunk_index": 0, "text": "제목: 무관\n본문: 내용"}
    ])

    called = []
    monkeypatch.setattr(rag_answer.llm, "chat", lambda *a, **kw: called.append(1))
    res = rag_answer.answer("아무 질문")
    assert res["insufficient"] is True
    assert res["sources"] == []
    assert called == []


def test_rag_answer_handles_missing_created_at_and_citations(monkeypatch, tmp_path):
    monkeypatch.setattr(rag_answer, "ANSWER_LOG", tmp_path / "rag_answers.jsonl")
    monkeypatch.setattr(rag_answer.index, "search", lambda q, k, where=None: [
        {"post_id": "p1", "title": "팽이 글", "score": 0.85, "movie_title": "인셉션", "movie_id": 27205,
         "created_at": None, "chunk_index": 0, "text": "제목: 팽이 글\n본문: 흔들림"}
    ])
    monkeypatch.setattr(rag_answer.llm, "chat", lambda messages, **kw: SimpleNamespace(
        text="흔들렸다는 의견이 있습니다 [1].", model="m1", provider="deepinfra", attempts=[]
    ))
    res = rag_answer.answer("팽이?")
    assert res["insufficient"] is False
    assert res["sources"][0]["cited"] is True


# ---------- tmdb.py ----------

def test_tmdb_auth_supports_v3_and_bearer(monkeypatch):
    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    with pytest.raises(tmdb.TMDBError) as exc:
        tmdb._auth()
    assert exc.value.code == "tmdb_not_configured"

    monkeypatch.setenv("TMDB_API_KEY", "abc123")
    assert tmdb._auth() == ({}, {"api_key": "abc123"})

    monkeypatch.setenv("TMDB_API_KEY", "eyJhbGciOiJIUzI1NiJ9.token")
    assert tmdb._auth() == ({"Authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.token"}, {})


def test_tmdb_cache_evicts_lru_and_expired(monkeypatch):
    monkeypatch.setattr(tmdb, "MAX_CACHE_SIZE", 2)
    with tmdb._cache_lock:
        tmdb._cache.clear()
    tmdb._cache_set(("k1", ()), {"v": 1}, ttl=60)
    tmdb._cache_set(("k2", ()), {"v": 2}, ttl=60)
    assert tmdb._cache_get(("k1", ())) == {"v": 1}  # k1을 최근 사용으로 갱신
    tmdb._cache_set(("k3", ()), {"v": 3}, ttl=60)   # k2가 밀려나야 함
    assert tmdb._cache_get(("k2", ())) is None
    assert tmdb._cache_get(("k1", ())) == {"v": 1}
    assert tmdb._cache_get(("k3", ())) == {"v": 3}

    tmdb._cache_set(("expired", ()), {"v": 0}, ttl=-1)
    assert tmdb._cache_get(("expired", ())) is None


def test_tmdb_upcoming_filters_past_and_sorts(monkeypatch):
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    soon = (date.today() + timedelta(days=2)).isoformat()
    later = (date.today() + timedelta(days=10)).isoformat()
    monkeypatch.setattr(tmdb, "_get", lambda path, params=None: {
        "results": [
            {"id": 1, "title": "지남", "release_date": yesterday},
            {"id": 3, "title": "나중", "release_date": later},
            {"id": 2, "title": "곧", "release_date": soon},
        ]
    })
    movies = tmdb.upcoming(limit=5)
    assert [m["tmdb_id"] for m in movies] == [2, 3]


def test_tmdb_movie_detail_falls_back_to_english_overview(monkeypatch):
    def fake_get(path, params=None, ttl=3600):
        if (params or {}).get("language") == "en-US":
            return {"id": 157336, "overview": "A team of explorers travel through a wormhole."}
        return {
            "id": 157336, "title": "인터스텔라", "original_title": "Interstellar",
            "release_date": "2014-11-06", "overview": "", "genres": [{"name": "SF"}],
            "runtime": 169, "credits": {"crew": [{"job": "Director", "name": "크리스토퍼 놀란"}], "cast": []},
        }

    monkeypatch.setattr(tmdb, "_get", fake_get)
    info = tmdb.movie_detail(157336)
    assert info["overview"] == "A team of explorers travel through a wormhole."
    assert info["directors"] == ["크리스토퍼 놀란"]


# ---------- llm.py ----------

def test_llm_uses_only_single_deepinfra_models(monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "CALL_LOG", tmp_path / "llm_calls.jsonl")
    monkeypatch.setattr(llm, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.delenv("LLM_CACHE", raising=False)
    monkeypatch.setenv("DEEPINFRA_API_KEY", "di-key")
    monkeypatch.setenv("GROQ_API_KEY", "groq-key")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")
    monkeypatch.delenv("DEEPINFRA_MODEL", raising=False)
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)

    providers = llm.available_providers()
    assert [p.label for p in providers] == ["deepinfra/deepseek-ai/DeepSeek-V4.1-Flash-1017"]
    assert llm.embedding_provider().label == "deepinfra/Qwen/Qwen3-Embedding-8B"

    calls = []

    class FakeCompletions:
        def create(self, model, **kwargs):
            calls.append(model)
            if len(calls) == 1:
                req = SimpleNamespace(method="POST", url="https://example.invalid/1", headers={})
                resp = SimpleNamespace(status_code=429, headers={}, request=req, history=[], next_request=None)
                raise openai.RateLimitError("rate limited", response=resp, body=None)
            msg = SimpleNamespace(content="성공 답변", tool_calls=None)
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)

    monkeypatch.setattr(llm, "_client", lambda p: SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions())))

    # 예비 모델로 넘어가지 않고 바로 LLMError를 던지며, 다음 호출은 쿨다운 없이 다시 시도한다.
    with pytest.raises(llm.LLMError):
        llm.chat([{"role": "user", "content": "안녕"}])
    res = llm.chat([{"role": "user", "content": "다시 안녕"}])
    assert res.text == "성공 답변" and res.provider == "deepinfra"
    assert calls == ["deepseek-ai/DeepSeek-V4.1-Flash-1017", "deepseek-ai/DeepSeek-V4.1-Flash-1017"]


# ---------- agent/mcp_client.py ----------

def test_mcp_connection_close_respects_expected_gen():
    conn = MCPConnection()
    conn._gen = 2
    conn._loop = object()
    conn._runner = object()
    conn._client = object()

    # 오래된 세대(1)로 close를 호출하면 현재 세대(2)의 연결을 건드리지 않는다.
    conn.close(expected_gen=1)
    assert conn._client is not None
    assert conn._runner is not None


# ---------- run.py ----------

def test_run_uses_port_from_dotenv(monkeypatch, tmp_path):
    import run

    env_file = tmp_path / ".env"
    env_file.write_text("PORT=5123\n", encoding="utf-8")
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(run, "IS_RELOAD", False)
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.setattr("sys.argv", ["run.py", "--no-browser", "--skip-index"])
    monkeypatch.setattr(run, "check_mongo", lambda: None)
    monkeypatch.setattr(run, "check_posts", lambda: 1)

    picked = {}
    monkeypatch.setattr(run, "pick_port", lambda p: picked.setdefault("wanted", p))
    import app as app_mod
    monkeypatch.setattr(app_mod, "warm_up_agent", lambda: None)
    monkeypatch.setattr(app_mod.app, "run", lambda **kw: picked.setdefault("ran", kw["port"]))

    run.main()
    assert picked["wanted"] == 5123
    assert picked["ran"] == 5123


# ---------- rag/index.py 멀티프로세스 동기화 및 CHROMA_URL ----------

def test_chroma_multiprocess_sync_reloads_on_external_update_and_rebuild(monkeypatch, tmp_path):
    import subprocess
    import sys

    from rag import index as rag_index

    chroma_dir = tmp_path / "chroma"
    monkeypatch.setenv("CHROMA_PATH", str(chroma_dir))
    monkeypatch.delenv("CHROMA_URL", raising=False)
    monkeypatch.setattr(rag_index, "_client", None)
    monkeypatch.setattr(rag_index, "_client_target", None)
    monkeypatch.setattr(rag_index, "_loaded_version", None)
    monkeypatch.setattr(llm, "embedding_model", lambda: "fake-embed")

    vec_map = {"q1": [1.0, 0.0], "q2": [0.0, 1.0], "q3": [0.5, 0.5]}
    monkeypatch.setattr(llm, "embed", lambda texts, kind="document": [vec_map[t] for t in texts])

    # 1) 부모 프로세스가 초기 색인을 만들고 검색(메모리에 HNSW 적재)
    col = rag_index._collection()
    rag_index._add(
        col,
        [{"id": "p1:0", "text": "첫 글", "metadata": {"post_id": "p1", "title": "첫 글", "movie_id": 0,
                                                      "movie_title": "", "tags": "", "author": "a",
                                                      "created_at": "2026-12-11T00:00:00", "section": "all",
                                                      "chunk_index": 0, "chunk_count": 1}}],
        [[1.0, 0.0]],
    )
    rag_index._bump_version()
    hits = rag_index.search("q1", k=3)
    assert [h["post_id"] for h in hits] == ["p1"]

    # 2) 별도 프로세스(예: Flask)가 p1을 지우고 p2를 넣은 뒤 버전 갱신
    child_update = (
        f"import os; os.environ['CHROMA_PATH'] = {str(chroma_dir)!r}; os.environ.pop('CHROMA_URL', None); "
        "import llm; llm.embedding_model = lambda: 'fake-embed'; "
        "from rag import index; col = index._collection(); "
        "col.delete(where={'post_id': 'p1'}); "
        "index._add(col, [{'id': 'p2:0', 'text': '새 글', 'metadata': {'post_id': 'p2', 'title': '새 글', "
        "'movie_id': 0, 'movie_title': '', 'tags': '', 'author': 'b', 'created_at': '2026-12-11T01:00:00', "
        "'section': 'all', 'chunk_index': 0, 'chunk_count': 1}}], [[0.0, 1.0]]); "
        "index._bump_version()"
    )
    subprocess.run([sys.executable, "-c", child_update], check=True)

    hits = rag_index.search("q2", k=3)
    assert [h["post_id"] for h in hits] == ["p2"]

    # 3) 별도 프로세스가 컬렉션 전체를 삭제하고 p3로 재구축
    child_rebuild = (
        f"import os; os.environ['CHROMA_PATH'] = {str(chroma_dir)!r}; os.environ.pop('CHROMA_URL', None); "
        "import llm; llm.embedding_model = lambda: 'fake-embed'; "
        "from rag import index; index._chroma().delete_collection(index.COLLECTION); "
        "col = index._collection(); "
        "index._add(col, [{'id': 'p3:0', 'text': '재구축 글', 'metadata': {'post_id': 'p3', 'title': '재구축 글', "
        "'movie_id': 0, 'movie_title': '', 'tags': '', 'author': 'c', 'created_at': '2026-12-11T02:00:00', "
        "'section': 'all', 'chunk_index': 0, 'chunk_count': 1}}], [[0.5, 0.5]]); "
        "index._bump_version()"
    )
    subprocess.run([sys.executable, "-c", child_rebuild], check=True)

    hits = rag_index.search("q3", k=3)
    assert [h["post_id"] for h in hits] == ["p3"]

    # 테스트 종료 전 전역 캐시 정리
    rag_index._client = None
    rag_index._client_target = None
    rag_index._loaded_version = None
    rag_index._reset_local_cache()


def test_chroma_url_uses_http_client_and_validates_scheme(monkeypatch):
    from rag import index as rag_index

    monkeypatch.setattr(rag_index, "_client", None)
    monkeypatch.setattr(rag_index, "_client_target", None)
    monkeypatch.setattr(rag_index, "_loaded_version", None)

    monkeypatch.setenv("CHROMA_URL", "ftp://bad-host:8000")
    with pytest.raises(rag_index.RagIndexError):
        rag_index._chroma()

    seen = {}

    def fake_http_client(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(kind="http")

    monkeypatch.setenv("CHROMA_URL", "https://chroma.example.com:8443")
    monkeypatch.setattr(rag_index.chromadb, "HttpClient", fake_http_client)
    client = rag_index._chroma()
    assert client.kind == "http"
    assert seen == {"host": "chroma.example.com", "port": 8443, "ssl": True}

    rag_index._client = None
    rag_index._client_target = None


# ---------- api/posts.py 목록 검색(?q=) 및 프로젝션 ----------

def test_posts_api_search_builds_escaped_query_and_validates_length(monkeypatch):
    from app import create_app
    from api import posts as posts_api

    captured = {}

    class FakeCol:
        def aggregate(self, pipeline):
            captured["pipeline"] = pipeline
            return []

    monkeypatch.setattr(posts_api, "posts_collection", lambda: FakeCol())
    client = create_app().test_client()

    res = client.get("/api/posts?q=" + ("a" * 101))
    assert res.status_code == 400
    assert res.get_json()["error"]["code"] == "validation_error"

    res = client.get("/api/posts?q=인셉션+.*&tag=질문")
    assert res.status_code == 200
    match = captured["pipeline"][0]["$match"]
    assert match["tags"] == "질문"
    assert len(match["$and"]) == 2
    assert match["$and"][1]["$or"][0]["title"]["$regex"] == r"\.\*"
    project = captured["pipeline"][2]["$project"]
    assert "body" not in project and "password_hash" not in project
    assert "comment_count" in project


def test_posts_api_tags_route_precedes_post_id(monkeypatch):
    from app import create_app
    from api import posts as posts_api

    class FakeCol:
        def aggregate(self, pipeline):
            return [{"_id": "결말해석", "count": 5}, {"_id": "질문", "count": 3}]

    monkeypatch.setattr(posts_api, "posts_collection", lambda: FakeCol())
    client = create_app().test_client()
    res = client.get("/api/posts/tags")
    assert res.status_code == 200
    assert res.get_json() == {"tags": [{"tag": "결말해석", "count": 5}, {"tag": "질문", "count": 3}]}


