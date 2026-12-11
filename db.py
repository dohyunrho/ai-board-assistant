"""MongoDB 연결과 게시글 문서 변환.

게시글은 `posts` 컬렉션 하나에 저장하고, 댓글은 게시글 문서 안의 `comments` 배열에 넣는다.
날짜는 datetime으로 저장한다. 그래야 나중에 주간 리포트에서 기간 조건으로 검색할 수 있다.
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
        "comment_count": len(doc.get("comments", [])),
        "created_at": _iso(doc.get("created_at")),
    }


def comment_to_dict(comment):
    return {
        "author": comment["author"],
        "body": comment["body"],
        "created_at": _iso(comment.get("created_at")),
    }


def post_detail(doc):
    """상세 화면용: 본문과 댓글 전체."""
    data = post_summary(doc)
    data["body"] = doc["body"]
    data["comments"] = [comment_to_dict(c) for c in doc.get("comments", [])]
    return data
