"""영화 API. 브라우저 대신 Flask가 TMDB를 호출한다(API 키를 숨기기 위해).

GET /api/movies/search?q=     제목 검색 (글 작성 자동완성, 영화 탐색 검색창)
GET /api/movies/now-playing   현재 상영작
GET /api/movies/upcoming      개봉 예정작
GET /api/movies/<tmdb_id>     영화 정보 + 우리 게시판의 해당 영화 글 목록
"""
from flask import Blueprint, jsonify, request
from pymongo import DESCENDING

import tmdb
from api.errors import ApiError
from db import post_summary, posts_collection

bp = Blueprint("movies", __name__, url_prefix="/api/movies")


def _call_tmdb(fn, *args):
    try:
        return fn(*args)
    except tmdb.TMDBError as err:
        raise ApiError(err.status, err.code, err.message)


@bp.get("/search")
def search():
    q = request.args.get("q", "").strip()
    if not q:
        raise ApiError(400, "validation_error", "검색어(q)를 입력하세요.")
    if len(q) > 100:
        raise ApiError(400, "validation_error", "검색어는 100자 이하로 입력하세요.")
    return jsonify({"movies": _call_tmdb(tmdb.search_movies, q)})


@bp.get("/now-playing")
def now_playing():
    return jsonify({"movies": _call_tmdb(tmdb.now_playing)})


@bp.get("/upcoming")
def upcoming():
    return jsonify({"movies": _call_tmdb(tmdb.upcoming)})


@bp.get("/<int:tmdb_id>")
def movie(tmdb_id):
    # 게시글은 우리 DB에 있으므로 TMDB가 실패해도 보여 준다.
    docs = posts_collection().find({"movie.tmdb_id": tmdb_id}).sort("created_at", DESCENDING)
    posts = [post_summary(d) for d in docs]
    try:
        info, error = tmdb.movie_detail(tmdb_id), None
    except tmdb.TMDBError as err:
        info, error = None, {"code": err.code, "message": err.message}
    return jsonify({"movie": info, "tmdb_error": error, "posts": posts})
