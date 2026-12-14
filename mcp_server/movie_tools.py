"""TMDB tool 2개. Day 1의 tmdb.py(캐시, 오류 처리 포함)를 그대로 부른다.

TMDB는 외부 서비스라 실패할 수 있다(키 오류, 호출 한도, 시간 초과, 네트워크).
tmdb.TMDBError는 @tool_errors가 {"error": {"code": "tmdb_timeout", ...}} 같은 결과로 바꾼다.
Agent는 이 오류를 읽고 최종 답변에 실패 이유를 적는다(과제 요구).
"""
from typing import Annotated

from pydantic import Field

import tmdb
from db import posts_collection
from mcp_server.common import ToolFail, clean_text, tool_errors

OVERVIEW_CHARS = 200


def _board_post_count(tmdb_id):
    return posts_collection().count_documents({"movie.tmdb_id": tmdb_id})


@tool_errors
def get_movie_info(
    title: Annotated[str, Field(description="영화 제목 (한국어나 원제)", max_length=100)],
    year: Annotated[int | None, Field(description="개봉 연도. 같은 제목이 여러 편일 때 고르는 데 쓴다", ge=1900, le=2100)] = None,
) -> dict:
    """TMDB에서 영화를 제목으로 찾아 줄거리(overview), 장르, 개봉일, 상영 시간, 평점, 감독, 출연진을 준다.
    게시판에 글이 없는 영화의 줄거리나 기본 정보를 물을 때도 이 tool을 쓴다.
    board_post_count는 우리 게시판에 이 영화로 쓴 글 수다. 다른 후보는 other_matches에 준다."""
    title = clean_text(title, "title", 100)
    matches = tmdb.search_movies(title, limit=5)
    if year:
        matches.sort(key=lambda m: (m["release_date"] or "")[:4] != str(year))  # 연도가 맞는 것을 앞으로
    if not matches:
        raise ToolFail("movie_not_found", f"TMDB에서 '{title}' 영화를 찾지 못했습니다. 다른 제목(원제 등)으로 다시 시도하세요.")

    info = tmdb.movie_detail(matches[0]["tmdb_id"])
    info.pop("poster_url", None)
    info["board_post_count"] = _board_post_count(info["tmdb_id"])
    info["other_matches"] = [{"tmdb_id": m["tmdb_id"], "title": m["title"], "release_date": m["release_date"]}
                             for m in matches[1:4]]
    return info


@tool_errors
def get_now_playing(
    limit: Annotated[int, Field(description="가져올 영화 수", ge=1, le=20)] = 10,
) -> dict:
    """한국에서 현재 상영 중인 영화 목록을 TMDB에서 가져온다. 각 영화에 우리 게시판 글 수(board_post_count)를 붙인다.
    상영작별 게시판 반응을 보려면 이어서 search_posts(movie_id=tmdb_id)를 부른다."""
    movies = tmdb.now_playing(limit=limit)
    return {
        "count": len(movies),
        "movies": [{
            "tmdb_id": m["tmdb_id"],
            "title": m["title"],
            "release_date": m["release_date"],
            "vote_average": m["vote_average"],
            "overview": (m["overview"] or "")[:OVERVIEW_CHARS],
            "board_post_count": _board_post_count(m["tmdb_id"]),
        } for m in movies],
    }
