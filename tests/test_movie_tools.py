"""TMDB tool 2개. tmdb 모듈 함수를 가짜로 바꿔 네트워크 없이 확인한다."""
import pytest

import tmdb
from tests.conftest import call


def movie(tmdb_id, title, date, **extra):
    return {"tmdb_id": tmdb_id, "title": title, "original_title": title, "release_date": date,
            "overview": "줄거리 " * 100, "poster_url": None, "vote_average": 8.0, **extra}


@pytest.fixture
def fake_tmdb(monkeypatch):
    matches = [movie(1, "기생충", "2000-01-01"), movie(496243, "기생충", "2019-05-30")]
    monkeypatch.setattr(tmdb, "search_movies", lambda title, limit: [m for m in matches if title in m["title"]])
    monkeypatch.setattr(tmdb, "movie_detail", lambda tmdb_id: movie(
        tmdb_id, "기생충", "2019-05-30", genres=["드라마"], runtime=131, directors=["봉준호"], cast=["송강호"]))
    monkeypatch.setattr(tmdb, "now_playing", lambda limit: [movie(27205, "인셉션", "2010-07-21"),
                                                            movie(2, "다른 영화", "2026-12-01")][:limit])


def test_get_movie_info_picks_year_and_counts_posts(mongo, fake_tmdb):
    err, data = call("get_movie_info", {"title": "기생충", "year": 2019})
    assert not err
    assert data["tmdb_id"] == 496243 and data["directors"] == ["봉준호"]
    assert data["board_post_count"] == 1
    assert data["other_matches"][0]["tmdb_id"] == 1
    assert "poster_url" not in data


def test_get_movie_info_errors(mongo, fake_tmdb, monkeypatch):
    err, data = call("get_movie_info", {"title": "없는 영화"})
    assert err and data["error"]["code"] == "movie_not_found"
    err, data = call("get_movie_info", {"title": "기생충", "year": 1800})
    assert err and data["error"]["code"] == "validation_error"

    def timeout(title, limit):
        raise tmdb.TMDBError("TMDB 응답이 너무 늦습니다.", 504, "tmdb_timeout")
    monkeypatch.setattr(tmdb, "search_movies", timeout)
    err, data = call("get_movie_info", {"title": "기생충"})
    assert err and data["error"] == {"code": "tmdb_timeout", "message": "TMDB 응답이 너무 늦습니다."}


def test_get_now_playing(mongo, fake_tmdb):
    err, data = call("get_now_playing", {"limit": 2})
    assert not err and data["count"] == 2
    inception = data["movies"][0]
    assert inception["board_post_count"] == 2
    assert len(inception["overview"]) <= 200  # 결과를 작게 유지


def test_get_now_playing_errors(monkeypatch):
    err, data = call("get_now_playing", {"limit": 0})
    assert err and data["error"]["code"] == "validation_error"

    def no_key(limit):
        raise tmdb.TMDBError("TMDB_API_KEY가 설정되지 않았습니다.", 503, "tmdb_not_configured")
    monkeypatch.setattr(tmdb, "now_playing", no_key)
    err, data = call("get_now_playing", {})
    assert err and data["error"]["code"] == "tmdb_not_configured"
