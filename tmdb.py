"""TMDB API 호출을 모아 두는 곳.

웹 API(api/movies.py)와 Day 4의 MCP tool이 모두 이 함수들을 쓴다.
- 지역은 한국(region=KR), 언어는 한국어(language=ko-KR)로 요청한다.
- 응답은 메모리에 잠시 저장(캐시)해서 같은 요청을 반복해서 보내지 않는다.
- 실패하면 TMDBError를 던지고, 메시지는 사용자에게 그대로 보여 줘도 되는 문장으로 쓴다.
"""
import os
import threading
import time
from collections import OrderedDict
from datetime import date

import requests

BASE_URL = "https://api.themoviedb.org/3"
POSTER_URL = "https://image.tmdb.org/t/p/w342"
TIMEOUT_SECONDS = 5
MAX_CACHE_SIZE = 256

_cache = OrderedDict()  # (path, params) -> (만료 시각, 응답 JSON)
_cache_lock = threading.Lock()


class TMDBError(Exception):
    def __init__(self, message, status=502, code="tmdb_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _auth():
    """TMDB 인증 정보를 (헤더, 쿼리 파라미터)로 돌려준다.

    TMDB 설정 화면에는 v3 "API 키"와 "API 읽기 액세스 토큰"(eyJ로 시작) 두 가지가 있다.
    어느 쪽을 넣어도 동작하게 한다.
    """
    key = os.getenv("TMDB_API_KEY", "").strip()
    if not key:
        raise TMDBError("TMDB_API_KEY가 설정되지 않았습니다. .env에 키를 넣어 주세요.", 503, "tmdb_not_configured")
    if key.startswith("eyJ"):
        return {"Authorization": f"Bearer {key}"}, {}
    return {}, {"api_key": key}


def _cache_get(cache_key):
    now = time.time()
    with _cache_lock:
        cached = _cache.get(cache_key)
        if not cached:
            return None
        if cached[0] <= now:
            _cache.pop(cache_key, None)
            return None
        _cache.move_to_end(cache_key)
        return cached[1]


def _cache_set(cache_key, data, ttl):
    now = time.time()
    with _cache_lock:
        _cache[cache_key] = (now + ttl, data)
        _cache.move_to_end(cache_key)
        if len(_cache) > MAX_CACHE_SIZE:
            expired = [k for k, (exp, _) in _cache.items() if exp <= now]
            for k in expired:
                _cache.pop(k, None)
            while len(_cache) > MAX_CACHE_SIZE:
                _cache.popitem(last=False)


def _get(path, params=None, ttl=3600):
    params = {"language": "ko-KR", **(params or {})}
    cache_key = (path, tuple(sorted(params.items())))
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    headers, auth_params = _auth()
    try:
        resp = requests.get(
            BASE_URL + path,
            params={**params, **auth_params},
            headers=headers,
            timeout=TIMEOUT_SECONDS,
        )
    except requests.Timeout:
        raise TMDBError("TMDB 응답이 너무 늦습니다. 잠시 후 다시 시도하세요.", 504, "tmdb_timeout")
    except requests.RequestException:
        # 예외 메시지에는 api_key가 든 URL이 들어 있을 수 있어서 그대로 내보내지 않는다.
        raise TMDBError("TMDB에 연결하지 못했습니다. 네트워크를 확인하세요.", 502, "tmdb_unreachable")

    if resp.status_code == 401:
        raise TMDBError("TMDB API 키가 올바르지 않습니다.", 502, "tmdb_unauthorized")
    if resp.status_code == 404:
        raise TMDBError("TMDB에서 영화를 찾을 수 없습니다.", 404, "movie_not_found")
    if resp.status_code == 429:
        raise TMDBError("TMDB 호출 한도를 넘었습니다. 잠시 후 다시 시도하세요.", 503, "tmdb_rate_limited")
    if not resp.ok:
        raise TMDBError(f"TMDB 오류가 발생했습니다 (HTTP {resp.status_code}).", 502)

    data = resp.json()
    _cache_set(cache_key, data, ttl)
    return data


def _poster(path):
    return POSTER_URL + path if path else None


def _summary(m):
    """목록·검색 결과용 영화 정보."""
    return {
        "tmdb_id": m["id"],
        "title": m.get("title") or m.get("original_title"),
        "original_title": m.get("original_title"),
        "release_date": m.get("release_date") or None,
        "overview": m.get("overview") or "",
        "poster_url": _poster(m.get("poster_path")),
        "vote_average": m.get("vote_average"),
    }


def search_movies(query, limit=10):
    data = _get("/search/movie", {"query": query, "region": "KR", "include_adult": "false"}, ttl=600)
    return [_summary(m) for m in data.get("results", [])[:limit]]


def now_playing(limit=20):
    data = _get("/movie/now_playing", {"region": "KR"})
    return [_summary(m) for m in data.get("results", [])[:limit]]


def upcoming(limit=20):
    """개봉 예정작. TMDB 결과에 이미 개봉한 영화가 섞여 오기도 해서 오늘 이후 개봉작만 남긴다."""
    data = _get("/movie/upcoming", {"region": "KR"})
    today = date.today().isoformat()
    movies = [_summary(m) for m in data.get("results", [])]
    movies = [m for m in movies if (m["release_date"] or "") >= today]
    movies.sort(key=lambda m: m["release_date"])
    return movies[:limit]


def movie_detail(tmdb_id):
    """상세 정보 + 감독, 주요 출연진. 한국어 줄거리가 비어 있으면 영어 줄거리를 보조로 가져온다."""
    m = _get(f"/movie/{tmdb_id}", {"append_to_response": "credits"}, ttl=86400)
    credits = m.get("credits", {})
    data = _summary(m)
    if not data["overview"]:
        try:
            en = _get(f"/movie/{tmdb_id}", {"language": "en-US"}, ttl=86400)
            data["overview"] = en.get("overview") or ""
        except TMDBError:
            pass
    data.update({
        "genres": [g["name"] for g in m.get("genres", [])],
        "runtime": m.get("runtime"),
        "directors": [c["name"] for c in credits.get("crew", []) if c.get("job") == "Director"],
        "cast": [c["name"] for c in credits.get("cast", [])[:5]],
    })
    return data
