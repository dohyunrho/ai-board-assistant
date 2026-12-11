"""게시글·댓글 API.

GET  /api/posts                    목록 (최신순, ?tag= ?movie_id= 로 거르기)
GET  /api/posts/<id>               상세 (본문, 댓글)
POST /api/posts                    작성
POST /api/posts/<id>/comments      댓글 작성

글이나 댓글을 저장하면 그 게시글의 RAG 색인도 바로 갱신한다(rag.index.index_post_safely).
색인이 실패해도 저장은 성공으로 응답하고, 실패는 logs/rag_index.jsonl에 남는다.
"""
from datetime import datetime

from flask import Blueprint, jsonify, request
from pymongo import DESCENDING

from api.errors import ApiError
from db import parse_object_id, post_detail, post_summary, posts_collection
from rag.index import index_post_safely

bp = Blueprint("posts", __name__, url_prefix="/api/posts")

TITLE_MAX = 100
BODY_MAX = 5000
AUTHOR_MAX = 30
COMMENT_MAX = 1000
TAG_MAX_COUNT = 5
TAG_MAX_LEN = 20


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


def _find_post_or_404(post_id):
    oid = parse_object_id(post_id)
    doc = posts_collection().find_one({"_id": oid}) if oid else None
    if doc is None:
        raise ApiError(404, "post_not_found", "게시글을 찾을 수 없습니다.")
    return doc


# ---------- 라우트 ----------

@bp.get("")
def list_posts():
    query = {}
    tag = request.args.get("tag", "").strip()
    if tag:
        query["tags"] = tag
    movie_id = request.args.get("movie_id", "").strip()
    if movie_id:
        if not movie_id.isdigit():
            raise ApiError(400, "validation_error", "movie_id는 숫자여야 합니다.")
        query["movie.tmdb_id"] = int(movie_id)

    docs = posts_collection().find(query).sort("created_at", DESCENDING)
    return jsonify({"posts": [post_summary(d) for d in docs]})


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
    }
    movie = _movie(data)
    if movie:
        doc["movie"] = movie

    result = posts_collection().insert_one(doc)
    doc["_id"] = result.inserted_id
    index_post_safely(result.inserted_id)
    return jsonify(post_detail(doc)), 201


@bp.post("/<post_id>/comments")
def add_comment(post_id):
    doc = _find_post_or_404(post_id)
    data = _json_body()
    comment = {
        "author": _author(data),
        "body": _required_text(data, "body", "댓글", COMMENT_MAX),
        "created_at": datetime.now(),
    }
    posts_collection().update_one({"_id": doc["_id"]}, {"$push": {"comments": comment}})
    doc["comments"] = doc.get("comments", []) + [comment]
    index_post_safely(doc["_id"])
    return jsonify(post_detail(doc)), 201
