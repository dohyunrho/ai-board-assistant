"""Gemini로 seed 게시글을 만들어 seed/posts.json에 저장한다.

실행:
    .venv\\Scripts\\python seed\\generate_seed.py                      # 전체 생성 (Gemini 13회 호출)
    .venv\\Scripts\\python seed\\generate_seed.py --only 27205 free    # 일부 영화만 다시 생성

무료 등급은 모델마다 하루 호출 수 제한이 있다(2026-12 기준 20회). 한도에 걸리면
.env의 GEMINI_MODEL을 다른 모델로 바꾸거나 다음 날 다시 실행한다.

흐름:
1. 아래 MOVIES에 적은 영화마다 TMDB에서 제목, 장르, 감독, 줄거리를 가져온다.
2. 영화마다 Gemini를 한 번씩 불러 글을 만든다. TMDB 정보를 프롬프트에 넣어서
   LLM이 영화 정보를 지어내지 않게 한다.
3. 응답을 검사하고 정리(태그 목록 밖의 태그 제거, 날짜 범위 맞추기)한 뒤 저장한다.

만들어진 posts.json은 커밋해 둔다. 그러면 다시 생성하지 않아도 같은 데이터를 재현할 수 있다.
설계 배경은 docs/plan.md 5절 참고.
"""
import argparse
import json
import os
import sys
import time
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from google import genai  # noqa: E402
from google.genai import errors as genai_errors  # noqa: E402
from google.genai import types  # noqa: E402

import tmdb  # noqa: E402
from seed.load_seed import SeedError, to_document  # noqa: E402

OUTPUT = Path(__file__).resolve().parent / "posts.json"
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")

# 태그는 이 목록 안에서만 고르게 한다. 같은 뜻이 다른 표기로 흩어지는 것을 막기 위해서다.
TAGS = [
    "결말해석", "떡밥", "쿠키영상", "관람후기", "질문", "토론", "추천", "기대평",
    "IMAX", "예매팁", "원작비교", "역사고증", "연출", "연기", "음악", "가족관람",
    "SF", "스릴러", "미스터리", "공포", "액션", "드라마", "애니메이션", "사극", "히어로",
]

# 작성자 닉네임. 여러 글에 같은 사람이 등장해야 실제 게시판처럼 보인다.
AUTHORS = [
    "moviefan01", "cinephile02", "nolanfan", "popcorn_kim", "midnight_movie", "봉준호덕후",
    "imax_lover", "영화보는곰", "주말극장", "스포주의", "히어로팬", "애니러버",
    "사극매니아", "드라마틱", "필름카메라", "엔딩크레딧", "한줄평", "영알못",
]

# 영화별 글 수와 내용, 날짜 범위(오늘 기준 며칠 전). docs/plan.md 5절의 분배표와 같다.
# kind: classic = 결말·줄거리 해석 가능 / recent = 개봉작, 줄거리 언급 금지 / upcoming = 개봉 전, 기대글만
# long: 본문을 길게 쓸 글 수. RAG에서 긴 본문을 chunk로 나누는 과정을 보여 주기 위해 필요하다.
MOVIES = [
    {"tmdb_id": 27205, "kind": "classic", "count": 4, "days": (10, 80), "long": 1,
     "guide": "3개는 '마지막 장면의 팽이가 멈췄는지' 묻는 비슷한 질문이다. 제목과 표현은 서로 다르게, "
              "같은 질문이 반복해서 올라온 것처럼 쓴다. 1개는 꿈의 단계(층) 구조를 정리한 긴 글이다. "
              "팽이 질문 중 하나에는 해석이 갈리는 댓글을 5개 이상 단다."},
    {"tmdb_id": 293670, "kind": "classic", "count": 3, "days": (15, 90), "long": 1,
     "guide": "누가 진짜 악인지, 결말을 어떻게 해석해야 하는지를 두고 의견이 갈리는 글. "
              "그중 하나는 댓글 6개 이상으로 논쟁이 이어지게 한다. 긴 글은 인물별 해석을 정리한 글로 한다."},
    {"tmdb_id": 491584, "kind": "classic", "count": 2, "days": (20, 90),
     "guide": "열린 결말 해석 질문, 상징(비닐하우스, 고양이 등) 이야기."},
    {"tmdb_id": 496243, "kind": "classic", "count": 2, "days": (20, 90), "long": 1,
     "guide": "결말 장면 해석, 계단·냄새 같은 상징 이야기. 긴 글은 상징을 하나씩 정리한 글로 한다."},
    {"tmdb_id": 1368337, "kind": "recent", "count": 3, "days": (20, 100), "long": 1,
     "guide": "IMAX로 꼭 봐야 하는지 논쟁(댓글 5개 이상), 원작 서사시 『오디세이아』를 미리 읽고 가야 하는지, 관람 후기. "
              "긴 글은 원작 서사시 『오디세이아』의 배경과 주요 에피소드를 정리한 예습 글로 한다(원작에 대한 일반 지식만 쓴다)."},
    {"tmdb_id": 969681, "kind": "recent", "count": 3, "days": (20, 110),
     "guide": "2개는 '쿠키 영상이 있는지, 끝까지 앉아 있어야 하는지' 묻는 비슷한 질문이다. "
              "댓글은 쿠키 개수나 내용을 단정하지 말고 '스포 안 할게요, 끝까지 보세요' 정도로만 답한다. "
              "1개는 관람 후기."},
    {"tmdb_id": 1084244, "kind": "recent", "count": 2, "days": (30, 150),
     "guide": "아이와 함께 본 가족 관람 후기, 이전 시리즈와 비교한 감상."},
    {"tmdb_id": 1058424, "kind": "recent", "count": 2, "days": (20, 120),
     "guide": "관람 후기, 나홍진 감독의 전작(추격자, 황해, 곡성)과 연출 스타일 비교."},
    {"tmdb_id": 1321179, "kind": "recent", "count": 3, "days": (30, 200),
     "guide": "역사 고증이 어디까지 맞는지 논쟁(댓글 5개 이상), 배우 연기 이야기, 관람 후기."},
    {"tmdb_id": 1300968, "kind": "recent", "count": 3, "days": (0, 6),
     "guide": "이번 주에 보고 온 관람 후기. 시리즈 전작과 비교, 원작 소설과 비교."},
    {"tmdb_id": 1170608, "kind": "upcoming", "count": 2, "days": (0, 6),
     "guide": "개봉 기대글, IMAX 예매 팁(어느 관, 어느 좌석)과 전편 복습 질문."},
    {"tmdb_id": 1003596, "kind": "upcoming", "count": 2, "days": (0, 6),
     "guide": "개봉 기대글, 스파이더맨: 브랜드 뉴 데이(2026년 7월에 이미 개봉)와 이어지는 떡밥이 있을지 추측하는 글."},
]

# 특정 영화와 관계없는 자유 글
FREE_POSTS = {"count": 2, "days": (1, 40),
              "guide": "'연말에 가족이나 친구와 볼 영화 추천해 주세요' 같은 추천 요청 글. "
                       "1개는 최근 3일 안에, 1개는 3~6주 전에 쓴 글로 한다."}

KIND_RULES = {
    "classic": "이 영화는 오래전에 개봉해서 줄거리와 결말을 이야기해도 된다. "
               "단, 대사를 그대로 인용하거나 줄거리를 길게 옮겨 적지 않는다.",
    "recent": "이 영화는 최근 개봉작이다. 너는 이 영화의 실제 줄거리와 결말을 정확히 모를 수 있으므로 "
              "줄거리, 장면, 결말, 등장인물의 행동을 지어내지 않는다. 아래 TMDB 정보에 있는 사실만 쓰고, "
              "관람 경험(극장, 포맷, 분위기, 러닝타임 체감), 감독·배우 이야기, 원작이나 전작과의 일반적인 비교, "
              "개인적인 감상 위주로 쓴다. 흥행 수치나 쿠키 개수 같은 확인되지 않은 사실을 단정하지 않는다.",
    "upcoming": "이 영화는 아직 개봉하지 않았다. 본 사람이 없으므로 기대평, 예매 계획, 전편 이야기만 쓴다. "
                "줄거리나 장면을 지어내지 않는다.",
}


class Comment(BaseModel):
    author: str
    body: str
    minutes_after: int


class Post(BaseModel):
    title: str
    body: str
    author: str
    tags: list[str]
    days_ago: int
    time: str
    comments: list[Comment]


class PostList(BaseModel):
    posts: list[Post]


TODAY = date.today()

COMMON_RULES = f"""너는 한국 영화 커뮤니티 게시판의 글을 만드는 도우미다.
실제 사용자가 쓴 것처럼 자연스러운 한국어 구어체로 쓴다.

오늘은 {TODAY.isoformat()}이다. 각 글은 오늘에서 days_ago일 전에 쓴 글이므로,
글을 쓴 날짜 기준으로 개봉 전인지 후인지가 맞아야 한다.
이 게시판에서 다루는 영화의 한국 개봉일:
{chr(10).join(f"- {title}: {released}" for title, released in [
    ("왕과 사는 남자", "2026-02-04"), ("토이 스토리 5", "2026-06-17"), ("호프", "2026-07-15"),
    ("스파이더맨: 브랜드 뉴 데이", "2026-07-29"), ("오디세이", "2026-08-05"),
    ("헝거게임 50번째 추첨의 날", "2026-11-18"), ("듄: 파트 3", "2026-12-16"), ("어벤져스: 둠스데이", "2026-12-16"),
])}

규칙:
- 본문은 2~6문장. 몇 개는 8문장 이상으로 길게 써도 된다.
- 작성자(author)는 다음 목록에서만 고른다: {", ".join(AUTHORS)}
- 댓글 작성자도 같은 목록에서 고르고, 글쓴이가 자기 글에 답글을 다는 것도 괜찮다.
- 태그(tags)는 다음 목록에서만 1~4개 고른다: {", ".join(TAGS)}
- days_ago는 오늘 기준 며칠 전 글인지, time은 "HH:MM" 형식의 작성 시각이다.
- 댓글의 minutes_after는 글 작성 후 몇 분 뒤에 달린 댓글인지다 (5~3000).
- 댓글 수는 글마다 0~7개로 다양하게 한다.
- 영화 대사를 그대로 인용하지 않는다.
"""


def build_prompt(movie_info, spec):
    lines = [
        COMMON_RULES,
        KIND_RULES[spec["kind"]],
        "",
        "[TMDB 영화 정보]",
        f"제목: {movie_info['title']} ({movie_info.get('original_title') or ''})",
        f"한국 개봉일: {movie_info.get('release_date') or '미정'}",
        f"장르: {', '.join(movie_info['genres'])}",
        f"감독: {', '.join(movie_info['directors'])}",
        f"출연: {', '.join(movie_info['cast'])}",
        f"러닝타임: {movie_info.get('runtime') or '-'}분",
        f"소개: {movie_info.get('overview') or '-'}",
        "",
        f"[요청] 이 영화에 관한 게시글 {spec['count']}개를 만든다.",
        f"days_ago는 {spec['days'][0]}~{spec['days'][1]} 사이로 서로 다르게 한다.",
        f"내용: {spec['guide']}",
    ]
    if spec.get("long"):
        lines.append(f"그중 {spec['long']}개는 본문을 900~1500자, 문단 4개 이상의 긴 글로 쓴다. "
                     "문단 사이에는 빈 줄을 넣는다.")
    return "\n".join(lines)


def build_free_prompt():
    return "\n".join([
        COMMON_RULES,
        "특정 영화 하나에 관한 글이 아니다. 추천 댓글에는 다음 영화들만 언급한다: "
        "인셉션, 곡성, 버닝, 기생충, 오디세이, 스파이더맨: 브랜드 뉴 데이, 토이 스토리 5, 호프, 왕과 사는 남자, "
        "헝거게임 50번째 추첨의 날, 듄: 파트 3, 어벤져스: 둠스데이. "
        "최근 개봉작의 줄거리는 지어내지 않는다.",
        "",
        f"[요청] 게시글 {FREE_POSTS['count']}개를 만든다.",
        f"days_ago는 {FREE_POSTS['days'][0]}~{FREE_POSTS['days'][1]} 사이로 한다.",
        f"내용: {FREE_POSTS['guide']}",
    ])


def call_gemini(client, prompt, retries=4):
    """JSON 스키마를 지정해서 호출한다. 일시적인 오류(429, 503)는 기다렸다가 다시 시도한다."""
    for attempt in range(retries):
        try:
            resp = client.models.generate_content(
                model=MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=PostList,
                    temperature=1.0,
                ),
            )
            return PostList.model_validate_json(resp.text).posts
        except genai_errors.APIError as err:
            if err.code in (429, 500, 503) and attempt < retries - 1:
                wait = 10 * (attempt + 1)
                print(f"  Gemini 오류 {err.code}, {wait}초 후 다시 시도합니다.")
                time.sleep(wait)
                continue
            raise


def clean(post, days_range, movie):
    """LLM 응답을 seed 형식에 맞게 정리한다."""
    lo, hi = days_range
    tags = [t for t in post.tags if t in TAGS][:4] or ["질문"]
    author = post.author if post.author in AUTHORS else AUTHORS[0]
    comments = [
        {
            "author": c.author if c.author in AUTHORS else AUTHORS[1],
            "body": c.body.strip(),
            "minutes_after": max(5, min(c.minutes_after, 3000)),
        }
        for c in post.comments
        if c.body.strip()
    ]
    return {
        "title": post.title.strip(),
        "body": post.body.strip(),
        "author": author,
        "tags": tags,
        "movie": movie,
        "days_ago": max(lo, min(post.days_ago, hi)),
        "time": post.time,
        "comments": comments,
    }


def main():
    parser = argparse.ArgumentParser(description="Gemini로 seed 게시글을 만든다.")
    parser.add_argument(
        "--only", nargs="+", metavar="TMDB_ID",
        help="이 영화들의 글만 다시 만들어 기존 posts.json에서 바꿔 끼운다. 자유 글은 free. "
             "(무료 등급은 하루 호출 수가 적어서 전체를 다시 만들기 부담스러울 때 쓴다)",
    )
    args = parser.parse_args()

    if not os.getenv("GEMINI_API_KEY"):
        sys.exit("GEMINI_API_KEY가 .env에 없습니다.")
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

    only = set(args.only or [])
    if only and not OUTPUT.exists():
        sys.exit("--only는 기존 posts.json이 있을 때만 쓸 수 있습니다.")
    unknown = only - {str(s["tmdb_id"]) for s in MOVIES} - {"free"}
    if unknown:
        sys.exit(f"MOVIES에 없는 id입니다: {', '.join(sorted(unknown))}")

    def selected(key):
        return not only or key in only

    items = []
    for spec in MOVIES:
        if not selected(str(spec["tmdb_id"])):
            continue
        info = tmdb.movie_detail(spec["tmdb_id"])
        print(f"{info['title']}: 글 {spec['count']}개 생성 중…")
        posts = call_gemini(client, build_prompt(info, spec))
        if len(posts) != spec["count"]:
            print(f"  요청 {spec['count']}개, 받은 글 {len(posts)}개")
        movie = {"tmdb_id": info["tmdb_id"], "title": info["title"]}
        items += [clean(p, spec["days"], movie) for p in posts[: spec["count"]]]

    if selected("free"):
        print("자유 글 생성 중…")
        posts = call_gemini(client, build_free_prompt())
        items += [clean(p, FREE_POSTS["days"], None) for p in posts[: FREE_POSTS["count"]]]

    if only:
        # 다시 만들지 않은 영화의 기존 글은 그대로 둔다.
        def key_of(item):
            return str(item["movie"]["tmdb_id"]) if item["movie"] else "free"
        kept = [x for x in json.loads(OUTPUT.read_text(encoding="utf-8")) if key_of(x) not in only]
        items = kept + items

    # load_seed.py와 같은 규칙으로 검사해서, 적재할 때 실패할 데이터는 미리 걸러 낸다.
    valid = []
    for i, item in enumerate(items):
        try:
            to_document(item, i, datetime.now())
            valid.append(item)
        except SeedError as err:
            print(f"  버림: {err}")

    valid.sort(key=lambda x: (-x["days_ago"], x["time"]))
    OUTPUT.write_text(json.dumps(valid, ensure_ascii=False, indent=2), encoding="utf-8")
    recent = sum(1 for x in valid if x["days_ago"] <= 6)
    long_posts = sum(1 for x in valid if len(x["body"]) >= 800)
    comments = sum(len(x["comments"]) for x in valid)
    print(f"{OUTPUT.name}에 게시글 {len(valid)}개, 댓글 {comments}개를 저장했습니다. "
          f"(최근 7일 글 {recent}개, 800자 이상 긴 글 {long_posts}개)")


if __name__ == "__main__":
    main()
