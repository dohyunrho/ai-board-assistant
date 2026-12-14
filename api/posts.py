"""게시글·댓글 API.

GET    /api/posts                              목록 (최신순, ?tag= ?movie_id= 로 거르기)
GET    /api/posts/<id>                         상세 (본문, 댓글)
POST   /api/posts                              작성 (password 필수)
PATCH  /api/posts/<id>                         수정 (password + 바꿀 필드만)
DELETE /api/posts/<id>                         삭제 (password)
POST   /api/posts/<id>/comments                댓글 작성 (password 필수)
PATCH  /api/posts/<id>/comments/<comment_id>   댓글 수정 (password, body)
DELETE /api/posts/<id>/comments/<comment_id>   댓글 삭제 (password)

로그인이 없으므로 글과 댓글마다 비밀번호를 받아 해시로 저장하고, 수정·삭제할 때 맞는지 확인한다.
.env의 ADMIN_PASSWORD는 모든 글과 댓글을 수정·삭제할 수 있다(비밀번호 없이 넣은 seed 글 관리용).

글이나 댓글이 바뀌면 그 게시글의 RAG 색인을 백그라운드 큐로 갱신한다(rag.index.index_post_async).
글을 지우면 그 글의 chunk도 색인에서 지운다. 색인이 실패해도 저장·삭제는 성공으로 응답하고,
실패는 logs/rag_index.jsonl에 남는다.
"""
import hmac
import os
import re
from datetime import datetime

from bson import ObjectId
from flask import Blueprint, jsonify, request
from pymongo import DESCENDING
from werkzeug.security import check_password_hash, generate_password_hash

from api.errors import ApiError
from db import parse_object_id, post_detail, post_summary, posts_collection
from rag.index import index_post_async

bp = Blueprint("posts", __name__, url_prefix="/api/posts")

TITLE_MAX = 100
BODY_MAX = 5000
AUTHOR_MAX = 30
COMMENT_MAX = 1000
TAG_MAX_COUNT = 5
TAG_MAX_LEN = 20
PASSWORD_MIN = 4
PASSWORD_MAX = 64


# ---------- 입력값 검증 ----------

def _json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(400, "invalid_json", "요청 본문은 JSON 객체여야 합니다.")
    return data


def _josa(word, with_batchim, without_batchim):
    """마지막 글자에 받침이 있으면 앞의 조사, 없으면 뒤의 조사 (제목을 / 댓글을 / 작성자를)."""
    last = word[-1]
    if "가" <= last <= "힣" and (ord(last) - ord("가")) % 28:
        return word + with_batchim
    return word + without_batchim


def _required_text(data, field, label, max_len):
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ApiError(400, "validation_error", f"{_josa(label, '을', '를')} 입력하세요.")
    value = value.strip()
    if len(value) > max_len:
        raise ApiError(400, "validation_error", f"{_josa(label, '은', '는')} {max_len}자 이하로 입력하세요.")
    return value


def _author(data):
    # 로그인이 없으므로 작성자는 비워 두면 "익명"으로 저장한다.
    value = data.get("author")
    if value is None or (isinstance(value, str) and not value.strip()):
        return "익명"
    return _required_text(data, "author", "작성자", AUTHOR_MAX)


def _tags(data):
    """태그는 ["a", "b"] 또는 "a, b" 둘 다 받는다. 앞의 #, 공백, 중복은 정리한다."""
    raw = data.get("tags", [])
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
        raise ApiError(400, "validation_error", "태그는 문자열 목록이어야 합니다.")

    tags = []
    for tag in raw:
        tag = tag.strip().lstrip("#").strip()
        if not tag or tag in tags:
            continue
        if len(tag) > TAG_MAX_LEN:
            raise ApiError(400, "validation_error", f"태그는 {TAG_MAX_LEN}자 이하로 입력하세요.")
        tags.append(tag)
    if len(tags) > TAG_MAX_COUNT:
        raise ApiError(400, "validation_error", f"태그는 {TAG_MAX_COUNT}개까지 넣을 수 있습니다.")
    return tags


def _movie(data):
    """선택 필드. {"tmdb_id": 27205, "title": "인셉션"} 모양이어야 한다."""
    movie = data.get("movie")
    if movie is None:
        return None
    if not isinstance(movie, dict):
        raise ApiError(400, "validation_error", "movie는 객체여야 합니다.")
    tmdb_id = movie.get("tmdb_id")
    title = movie.get("title")
    if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
        raise ApiError(400, "validation_error", "movie.tmdb_id는 양의 정수여야 합니다.")
    if not isinstance(title, str) or not title.strip():
        raise ApiError(400, "validation_error", "movie.title을 입력하세요.")
    return {"tmdb_id": tmdb_id, "title": title.strip()[:TITLE_MAX]}


def _new_password(data):
    """작성할 때 받는 비밀번호. 해시만 저장하고 원문은 어디에도 남기지 않는다."""
    value = data.get("password")
    if not isinstance(value, str) or not value:
        raise ApiError(400, "validation_error", "수정·삭제할 때 쓸 비밀번호를 입력하세요.")
    if not PASSWORD_MIN <= len(value) <= PASSWORD_MAX:
        raise ApiError(400, "validation_error", f"비밀번호는 {PASSWORD_MIN}~{PASSWORD_MAX}자로 입력하세요.")
    return generate_password_hash(value)


def _check_password(data, target, what):
    """수정·삭제 권한 확인. target은 글 문서나 댓글. 맞지 않으면 403."""
    given = data.get("password")
    if not isinstance(given, str) or not given:
        raise ApiError(400, "validation_error", "비밀번호를 입력하세요.")

    admin = os.getenv("ADMIN_PASSWORD", "")
    if admin and hmac.compare_digest(given.encode(), admin.encode()):  # 길이와 상관없이 같은 시간에 비교
        return
    stored = target.get("password_hash")
    if not stored:
        raise ApiError(403, "admin_only", f"비밀번호 없이 등록된 {what}입니다. 관리자 비밀번호로만 수정·삭제할 수 있습니다.")
    if not check_password_hash(stored, given):
        raise ApiError(403, "wrong_password", "비밀번호가 맞지 않습니다.")


def _find_post_or_404(post_id):
    oid = parse_object_id(post_id)
    doc = posts_collection().find_one({"_id": oid}) if oid else None
    if doc is None:
        raise ApiError(404, "post_not_found", "게시글을 찾을 수 없습니다.")
    return doc


def _find_comment_or_404(doc, comment_id):
    oid = parse_object_id(comment_id)
    for comment in doc.get("comments", []):
        if oid and comment.get("_id") == oid:
            return comment
    raise ApiError(404, "comment_not_found", "댓글을 찾을 수 없습니다.")


# ---------- 라우트 ----------

@bp.get("")
def list_posts():
    query = {}
    q = request.args.get("q", "").strip()
    if q:
        if len(q) > 100:
            raise ApiError(400, "validation_error", "검색어는 100자 이하로 입력하세요.")
        conditions = []
        for word in q.split()[:5]:
            pattern = {"$regex": re.escape(word), "$options": "i"}
            conditions.append({"$or": [{"title": pattern}, {"body": pattern}, {"comments.body": pattern}]})
        query["$and"] = conditions
    tag = request.args.get("tag", "").strip()
    if tag:
        query["tags"] = tag
    movie_id = request.args.get("movie_id", "").strip()
    if movie_id:
        if not movie_id.isdigit():
            raise ApiError(400, "validation_error", "movie_id는 숫자여야 합니다.")
        query["movie.tmdb_id"] = int(movie_id)

    # 목록에서는 본문·댓글 내용·비밀번호 해시를 MongoDB에서 내려받지 않고 댓글 수만 계산한다.
    pipeline = [
        {"$match": query},
        {"$sort": {"created_at": DESCENDING}},
        {"$project": {
            "title": 1, "author": 1, "tags": 1, "movie": 1,
            "created_at": 1, "updated_at": 1,
            "comment_count": {"$size": {"$ifNull": ["$comments", []]}},
        }},
    ]
    docs = posts_collection().aggregate(pipeline)
    return jsonify({"posts": [post_summary(d) for d in docs]})


@bp.get("/tags")
def list_tags():
    """게시판 전체에서 많이 쓰인 태그 목록(목록 화면 태그 필터 바용)."""
    rows = posts_collection().aggregate([
        {"$unwind": "$tags"},
        {"$group": {"_id": "$tags", "count": {"$sum": 1}}},
        {"$sort": {"count": -1, "_id": 1}},
        {"$limit": 12},
    ])
    return jsonify({"tags": [{"tag": r["_id"], "count": r["count"]} for r in rows]})


@bp.get("/<post_id>")
def get_post(post_id):
    return jsonify(post_detail(_find_post_or_404(post_id)))


@bp.post("")
def create_post():
    data = _json_body()
    doc = {
        "title": _required_text(data, "title", "제목", TITLE_MAX),
        "body": _required_text(data, "body", "본문", BODY_MAX),
        "author": _author(data),
        "tags": _tags(data),
        "comments": [],
        "created_at": datetime.now(),
        "password_hash": _new_password(data),
    }
    movie = _movie(data)
    if movie:
        doc["movie"] = movie

    result = posts_collection().insert_one(doc)
    doc["_id"] = result.inserted_id
    index_post_async(result.inserted_id)
    return jsonify(post_detail(doc)), 201


@bp.post("/<post_id>/comments")
def add_comment(post_id):
    doc = _find_post_or_404(post_id)
    data = _json_body()
    comment = {
        "_id": ObjectId(),
        "author": _author(data),
        "body": _required_text(data, "body", "댓글", COMMENT_MAX),
        "created_at": datetime.now(),
        "password_hash": _new_password(data),
    }
    posts_collection().update_one({"_id": doc["_id"]}, {"$push": {"comments": comment}})
    doc["comments"] = doc.get("comments", []) + [comment]
    index_post_async(doc["_id"])
    return jsonify(post_detail(doc)), 201


@bp.patch("/<post_id>")
def update_post(post_id):
    """보낸 필드만 바꾼다. movie에 null을 보내면 영화 연결을 뺀다. 작성자와 작성일은 바꾸지 않는다."""
    doc = _find_post_or_404(post_id)
    data = _json_body()
    _check_password(data, doc, "글")

    changes = {}
    if "title" in data:
        changes["title"] = _required_text(data, "title", "제목", TITLE_MAX)
    if "body" in data:
        changes["body"] = _required_text(data, "body", "본문", BODY_MAX)
    if "tags" in data:
        changes["tags"] = _tags(data)
    unset = {}
    if "movie" in data:
        movie = _movie(data)
        if movie:
            changes["movie"] = movie
        else:
            unset["movie"] = ""
    if not changes and not unset:
        raise ApiError(400, "validation_error", "바꿀 내용(title, body, tags, movie 중 하나 이상)을 보내세요.")

    changes["updated_at"] = datetime.now()
    update = {"$set": changes}
    if unset:
        update["$unset"] = unset
    posts_collection().update_one({"_id": doc["_id"]}, update)
    index_post_async(doc["_id"])
    return jsonify(post_detail(posts_collection().find_one({"_id": doc["_id"]})))


@bp.delete("/<post_id>")
def delete_post(post_id):
    doc = _find_post_or_404(post_id)
    _check_password(_json_body(), doc, "글")
    posts_collection().delete_one({"_id": doc["_id"]})
    index_post_async(doc["_id"])  # 글이 없으면 chunk를 지우기만 한다
    return jsonify({"deleted": str(doc["_id"])})


@bp.patch("/<post_id>/comments/<comment_id>")
def update_comment(post_id, comment_id):
    doc = _find_post_or_404(post_id)
    comment = _find_comment_or_404(doc, comment_id)
    data = _json_body()
    _check_password(data, comment, "댓글")
    body = _required_text(data, "body", "댓글", COMMENT_MAX)

    # comments 배열에서 이 댓글 하나만 고른다($[c]가 arrayFilters의 c와 짝).
    posts_collection().update_one(
        {"_id": doc["_id"]},
        {"$set": {"comments.$[c].body": body, "comments.$[c].updated_at": datetime.now()}},
        array_filters=[{"c._id": comment["_id"]}],
    )
    index_post_async(doc["_id"])
    return jsonify(post_detail(posts_collection().find_one({"_id": doc["_id"]})))


@bp.delete("/<post_id>/comments/<comment_id>")
def delete_comment(post_id, comment_id):
    doc = _find_post_or_404(post_id)
    comment = _find_comment_or_404(doc, comment_id)
    _check_password(_json_body(), comment, "댓글")
    posts_collection().update_one({"_id": doc["_id"]}, {"$pull": {"comments": {"_id": comment["_id"]}}})
    index_post_async(doc["_id"])
    return jsonify(post_detail(posts_collection().find_one({"_id": doc["_id"]})))
