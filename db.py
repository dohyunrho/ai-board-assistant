"""MongoDB 연결과 게시글 문서 변환.

게시글은 `posts` 컬렉션 하나에 저장하고, 댓글은 게시글 문서 안의 `comments` 배열에 넣는다.
날짜는 datetime으로 저장한다. 그래야 나중에 주간 리포트에서 기간 조건으로 검색할 수 있다.

글과 댓글에는 수정·삭제용 비밀번호의 해시(`password_hash`)가 들어 있다.
아래 변환 함수들은 내보낼 필드를 하나씩 골라 담으므로 해시는 API 응답, RAG 색인, MCP tool 어디로도 나가지 않는다.
"""
import os

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import DESCENDING, MongoClient

_client = None


def get_db():
    global _client
    if _client is None:
        uri = os.getenv("MONGO_URI", "mongodb://localhost:27017")
        _client = MongoClient(uri, serverSelectionTimeoutMS=3000)
    return _client[os.getenv("MONGO_DB", "ai_board")]


def posts_collection():
    return get_db()["posts"]


def ensure_indexes():
    col = posts_collection()
    col.create_index([("created_at", DESCENDING)])
    col.create_index("tags")
    col.create_index("movie.tmdb_id")


def ensure_comment_ids():
    """댓글마다 수정·삭제할 때 가리킬 고유 ID(`_id`)가 필요하다.
    ID가 없던 시절에 넣은 댓글(seed 등)에 ID를 채운다. 여러 번 실행해도 결과가 같다. 채운 글 수를 돌려준다."""
    col = posts_collection()
    fixed = 0
    for doc in col.find({"comments": {"$elemMatch": {"_id": {"$exists": False}}}}, {"comments": 1}):
        comments = [c if "_id" in c else {"_id": ObjectId(), **c} for c in doc["comments"]]
        col.update_one({"_id": doc["_id"]}, {"$set": {"comments": comments}})
        fixed += 1
    return fixed


def parse_object_id(value):
    """문자열을 ObjectId로 바꾼다. 형식이 틀리면 None."""
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


def _iso(dt):
    return dt.isoformat(timespec="seconds") if dt else None


def post_summary(doc):
    """목록 화면용: 본문과 댓글 내용은 빼고 개수만."""
    return {
        "id": str(doc["_id"]),
        "title": doc["title"],
        "author": doc["author"],
        "tags": doc.get("tags", []),
        "movie": doc.get("movie"),
        "comment_count": doc["comment_count"] if "comment_count" in doc else len(doc.get("comments", [])),
        "created_at": _iso(doc.get("created_at")),
        "updated_at": _iso(doc.get("updated_at")),
    }


def comment_to_dict(comment):
    return {
        "id": str(comment["_id"]) if comment.get("_id") else None,
        "author": comment["author"],
        "body": comment["body"],
        "created_at": _iso(comment.get("created_at")),
        "updated_at": _iso(comment.get("updated_at")),
    }


def post_detail(doc):
    """상세 화면용: 본문과 댓글 전체."""
    data = post_summary(doc)
    data["body"] = doc["body"]
    data["comments"] = [comment_to_dict(c) for c in doc.get("comments", [])]
    return data
