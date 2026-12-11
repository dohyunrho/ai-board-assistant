"""chunk의 임베딩을 만들어 Chroma에 저장(색인)하고, 질문과 가까운 chunk를 찾는다.

실행:
    .venv\\Scripts\\python -m rag.index --rebuild        # 전체 다시 색인
    .venv\\Scripts\\python -m rag.index "인셉션 결말"     # 검색해 보기

- 임베딩은 llm.embed()로 만든다(DeepInfra Qwen3-Embedding-8B, 키가 없으면 Gemini). Chroma의 기본 임베딩(영어 중심)은 쓰지 않고,
  벡터를 직접 넣는다.
- 거리는 코사인 거리(cosine)를 쓴다. 점수 = 1 - 거리 → 1에 가까울수록 비슷하다.
- 새 글이나 댓글이 저장되면 그 게시글의 chunk만 지우고 다시 넣는다(index_post).
- 색인할 때 쓴 임베딩 모델 이름을 컬렉션에 적어 둔다. 모델이 바뀌면 벡터끼리 비교할 수 없으므로
  검색할 때 다르면 다시 색인하라고 알려 준다.
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import chromadb

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import llm  # noqa: E402
from db import parse_object_id, post_detail, posts_collection  # noqa: E402
from rag.documents import post_to_chunks  # noqa: E402

COLLECTION = "post_chunks"
INDEX_LOG = ROOT / "logs" / "rag_index.jsonl"

_client = None


class RagIndexError(Exception):
    pass


def _chroma():
    global _client
    if _client is None:
        path = os.getenv("CHROMA_PATH", "").strip() or str(ROOT / "chroma_data")
        _client = chromadb.PersistentClient(path=path)
    return _client


def _collection():
    return _chroma().get_or_create_collection(
        COLLECTION,
        configuration={"hnsw": {"space": "cosine"}},
        metadata={"embedding_model": llm.embedding_model()},
    )


def _log(entry):
    INDEX_LOG.parent.mkdir(exist_ok=True)
    entry = {"time": datetime.now().isoformat(timespec="seconds"), **entry}
    with INDEX_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _embed_chunks(chunks):
    return llm.embed([c["text"] for c in chunks]) if chunks else []


def _add(col, chunks, vectors):
    if not chunks:
        return
    col.add(
        ids=[c["id"] for c in chunks],
        documents=[c["text"] for c in chunks],
        metadatas=[c["metadata"] for c in chunks],
        embeddings=vectors,
    )


# 두 함수 모두 "임베딩을 먼저 만들고, 성공한 뒤에 기존 것을 지우고 넣는다".
# 순서를 거꾸로 하면 임베딩이 실패했을 때 기존 색인까지 사라진다.

def rebuild_index():
    """모든 게시글을 다시 색인한다."""
    posts = [post_detail(d) for d in posts_collection().find()]
    chunks = [c for p in posts for c in post_to_chunks(p)]
    vectors = _embed_chunks(chunks)
    try:
        _chroma().delete_collection(COLLECTION)
    except Exception:  # noqa: BLE001  처음 만들 때는 지울 컬렉션이 없다
        pass
    _add(_collection(), chunks, vectors)
    _log({"action": "rebuild", "posts": len(posts), "chunks": len(chunks), "model": llm.embedding_model()})
    return {"posts": len(posts), "chunks": len(chunks)}


def _check_model(col):
    """색인을 만든 임베딩 모델과 지금 설정이 같은지 확인한다. 다르면 벡터끼리 비교할 수 없다."""
    indexed_with = (col.metadata or {}).get("embedding_model")
    if indexed_with and indexed_with != llm.embedding_model():
        raise RagIndexError(f"색인은 {indexed_with}로 만들었는데 지금 설정은 {llm.embedding_model()}입니다. "
                            "다시 색인하세요(--rebuild).")


def index_post(post_id):
    """게시글 하나의 chunk를 새로 만들어 바꿔 넣는다(새 글, 새 댓글이 생겼을 때)."""
    _check_model(_collection())
    oid = parse_object_id(post_id)
    doc = posts_collection().find_one({"_id": oid}) if oid else None
    chunks = post_to_chunks(post_detail(doc)) if doc else []
    vectors = _embed_chunks(chunks)
    col = _collection()
    col.delete(where={"post_id": str(post_id)})
    _add(col, chunks, vectors)
    _log({"action": "index_post", "post_id": str(post_id), "chunks": len(chunks)})
    return len(chunks)


def index_post_safely(post_id):
    """API에서 부르는 버전. 색인이 실패해도 글 저장은 성공해야 하므로 예외를 밖으로 내보내지 않는다.
    실패하면 로그에 남기고, 나중에 --rebuild로 다시 맞출 수 있다."""
    try:
        return index_post(post_id)
    except Exception as err:  # noqa: BLE001
        _log({"action": "index_post", "post_id": str(post_id), "ok": False, "error": str(err)[:300]})
        return None


def search(query, k=5, where=None):
    """질문과 가장 가까운 chunk k개. 점수(score)가 높을수록 비슷하다."""
    col = _collection()
    if col.count() == 0:
        raise RagIndexError("색인이 비어 있습니다. 먼저 `python -m rag.index --rebuild`를 실행하세요.")
    _check_model(col)

    vector = llm.embed([query], kind="query")[0]  # 질문용 지시문이 붙는다
    res = col.query(query_embeddings=[vector], n_results=min(k, col.count()), where=where)
    hits = []
    for chunk_id, text, meta, dist in zip(res["ids"][0], res["documents"][0], res["metadatas"][0], res["distances"][0]):
        hits.append({"chunk_id": chunk_id, "score": round(1 - dist, 4), "text": text, **meta})
    return hits


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    args = sys.argv[1:]
    if not args:
        sys.exit('사용법: python -m rag.index --rebuild | python -m rag.index "질문"')
    if args[0] == "--rebuild":
        result = rebuild_index()
        print(f"게시글 {result['posts']}개 → chunk {result['chunks']}개를 색인했습니다.")
    else:
        for h in search(" ".join(args)):
            print(f"{h['score']:.3f}  {h['title']}  ({h['section']} {h['chunk_index'] + 1}/{h['chunk_count']})")
