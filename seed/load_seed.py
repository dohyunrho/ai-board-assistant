"""seed/posts.json을 MongoDB에 넣는다.

실행:
    .venv\\Scripts\\python seed\\load_seed.py            # posts 컬렉션이 비어 있을 때만 넣는다
    .venv\\Scripts\\python seed\\load_seed.py --reset    # 기존 게시글을 모두 지우고 다시 넣는다

posts.json 항목 형식:
{
  "title": "인셉션 마지막 팽이, 결국 멈춘 건가요?",
  "body": "...",
  "author": "moviefan01",
  "tags": ["결말해석", "SF"],
  "movie": {"tmdb_id": 27205, "title": "인셉션"},   // 특정 영화가 없으면 null
  "days_ago": 3,          // 오늘 기준 며칠 전 글인지
  "time": "21:30",        // 그날 몇 시에 썼는지
  "comments": [
    {"author": "cinephile02", "body": "...", "minutes_after": 45}   // 글 작성 후 몇 분 뒤 댓글인지
  ]
}

날짜를 고정값 대신 "며칠 전"으로 적는 이유: 언제 seed를 넣어도 최근 7일 글이 생겨서
주간 리포트를 시연할 수 있게 하려는 것이다.
"""
import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bson import ObjectId  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from db import ensure_indexes, posts_collection  # noqa: E402

DEFAULT_FILE = Path(__file__).resolve().parent / "posts.json"


class SeedError(Exception):
    pass


def _text(item, field, where):
    value = item.get(field)
    if not isinstance(value, str) or not value.strip():
        raise SeedError(f"{where}: '{field}'가 비어 있거나 문자열이 아닙니다.")
    return value.strip()


def _int(item, field, where, minimum=0):
    value = item.get(field)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise SeedError(f"{where}: '{field}'는 {minimum} 이상의 정수여야 합니다.")
    return value


def to_document(item, index, now):
    where = f"{index + 1}번째 글"
    if not isinstance(item, dict):
        raise SeedError(f"{where}: 객체가 아닙니다.")

    hour, minute = 12, 0
    if item.get("time"):
        try:
            hour, minute = (int(x) for x in item["time"].split(":"))
            if not (0 <= hour < 24 and 0 <= minute < 60):
                raise ValueError
        except (ValueError, AttributeError):
            raise SeedError(f"{where}: 'time'은 \"HH:MM\" 형식이어야 합니다.")

    days_ago = _int(item, "days_ago", where)
    created_at = (now - timedelta(days=days_ago)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if created_at > now:  # 오늘 글인데 시각이 아직 안 지났으면 지금 시각보다 조금 앞으로 당긴다
        created_at = now - timedelta(minutes=30)

    tags = item.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise SeedError(f"{where}: 'tags'는 문자열 목록이어야 합니다.")

    doc = {
        "title": _text(item, "title", where),
        "body": _text(item, "body", where),
        "author": _text(item, "author", where),
        "tags": [t.strip() for t in tags if t.strip()][:5],
        "created_at": created_at,
        "comments": [],
    }

    movie = item.get("movie")
    if movie is not None:
        if not isinstance(movie, dict):
            raise SeedError(f"{where}: 'movie'는 객체이거나 null이어야 합니다.")
        doc["movie"] = {
            "tmdb_id": _int(movie, "tmdb_id", where, minimum=1),
            "title": _text(movie, "title", where),
        }

    for j, c in enumerate(item.get("comments", [])):
        cwhere = f"{where}의 {j + 1}번째 댓글"
        comment_at = created_at + timedelta(minutes=_int(c, "minutes_after", cwhere))
        doc["comments"].append({
            "_id": ObjectId(),  # 댓글 수정·삭제 때 가리킬 ID
            "author": _text(c, "author", cwhere),
            "body": _text(c, "body", cwhere),
            "created_at": min(comment_at, now),
        })
    doc["comments"].sort(key=lambda c: c["created_at"])
    return doc


def main():
    parser = argparse.ArgumentParser(description="seed/posts.json을 MongoDB에 넣는다.")
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE, help="seed JSON 파일 경로")
    parser.add_argument("--reset", action="store_true", help="기존 게시글을 모두 지우고 다시 넣는다")
    args = parser.parse_args()

    try:
        items = json.loads(args.file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        sys.exit(f"파일이 없습니다: {args.file}")
    except json.JSONDecodeError as err:
        sys.exit(f"JSON 형식 오류: {err}")
    if not isinstance(items, list):
        sys.exit("seed 파일의 최상위는 목록([...])이어야 합니다.")

    now = datetime.now()
    try:
        docs = [to_document(item, i, now) for i, item in enumerate(items)]
    except SeedError as err:
        sys.exit(f"seed 데이터 오류: {err}")

    col = posts_collection()
    existing = col.count_documents({})
    if existing and not args.reset:
        sys.exit(f"이미 게시글 {existing}개가 있습니다. 지우고 다시 넣으려면 --reset을 붙이세요.")
    if args.reset:
        deleted = col.delete_many({}).deleted_count
        print(f"기존 게시글 {deleted}개를 지웠습니다.")

    if docs:
        col.insert_many(docs)
    ensure_indexes()

    recent = sum(1 for d in docs if d["created_at"] >= now - timedelta(days=7))
    comments = sum(len(d["comments"]) for d in docs)
    print(f"게시글 {len(docs)}개, 댓글 {comments}개를 넣었습니다. (최근 7일 글 {recent}개)")


if __name__ == "__main__":
    main()
