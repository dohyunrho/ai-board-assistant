"""게시글을 RAG 문서(chunk)로 바꾼다.

게시글 하나 → chunk 여러 개. 각 chunk가 검색 단위이고, 임베딩도 chunk마다 만든다.

나누는 규칙
- 모든 chunk 맨 앞에 머리글(영화, 제목, 태그)을 붙인다.
  긴 본문을 자르면 뒷부분 chunk에는 "무슨 영화 이야기인지"가 빠지는데,
  머리글이 있으면 어느 chunk가 검색돼도 맥락이 남는다.
- 본문과 댓글을 합쳐 CHUNK_SIZE 이하면 chunk 하나로 둔다(대부분의 글).
  질문은 본문에, 답은 댓글에 있는 경우가 많아서 같이 두는 게 검색에 유리하다.
- 길면 본문과 댓글을 따로 나눈다.
  - 본문: 문단 → 문장 단위로 CHUNK_SIZE까지 채우고, 앞 chunk의 마지막 부분을
    CHUNK_OVERLAP만큼 다음 chunk 앞에 겹쳐 넣는다(경계에서 문맥이 끊기지 않게).
  - 댓글: 댓글은 하나하나가 독립된 의견이라 겹치지 않고 CHUNK_SIZE까지 묶는다.

크기 선택 근거(seed 33개 기준): 본문 중간값 230자, 본문+댓글 중간값 378자, 가장 긴 본문 1,261자.
500자로 잡으면 대부분의 글은 통째로 한 chunk, 긴 글 4개만 3~4개로 나뉜다.
"""
import re

CHUNK_SIZE = 500      # 글자 수 (머리글 제외)
CHUNK_OVERLAP = 100   # 본문 chunk끼리 겹치는 글자 수


def header(post):
    """모든 chunk 앞에 붙는 머리글."""
    parts = []
    if post.get("movie"):
        parts.append(f"[영화: {post['movie']['title']}]")
    parts.append(f"제목: {post['title']}")
    if post.get("tags"):
        parts.append("태그: " + ", ".join(post["tags"]))
    return " ".join(parts)


def _sentences(text):
    """문단을 나누고, 문단 안에서 문장 단위로 자른다."""
    pieces = []
    for paragraph in re.split(r"\n\s*\n", text.strip()):
        paragraph = " ".join(paragraph.split())
        if not paragraph:
            continue
        # 문장 끝(. ! ? 등) 뒤의 공백에서 자른다. 잘리지 않으면 문단 통째로.
        sentences = re.split(r"(?<=[.!?…])\s+", paragraph)
        pieces += [s for s in sentences if s]
        pieces.append("\n")  # 문단 경계 표시
    return pieces


def _split_long_sentence(sentence, size):
    return [sentence[i:i + size] for i in range(0, len(sentence), size)]


def split_body(text, size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """본문을 size 이하 조각으로 나누고, overlap만큼 앞 조각의 끝을 다음 조각 앞에 붙인다."""
    chunks, current = [], ""
    for piece in _sentences(text):
        if piece == "\n":
            if current and not current.endswith("\n"):
                current += "\n"
            continue
        for part in _split_long_sentence(piece, size):
            candidate = f"{current} {part}".strip() if current and not current.endswith("\n") else current + part
            if len(candidate) <= size:
                current = candidate
                continue
            chunks.append(current.strip())
            tail = current.strip()[-overlap:] if overlap else ""
            # 겹치는 부분은 단어 중간에서 시작하지 않게 첫 공백 뒤부터 쓴다.
            if " " in tail:
                tail = tail[tail.index(" ") + 1:]
            # tail + part가 size를 넘지 않게 tail을 줄이거나 생략한다.
            max_tail = size - len(part) - 1
            if tail and max_tail > 0:
                if len(tail) > max_tail:
                    tail = tail[-max_tail:]
                    if " " in tail:
                        tail = tail[tail.index(" ") + 1:]
                current = f"{tail} {part}".strip() if tail else part
            else:
                current = part
    if current.strip():
        chunks.append(current.strip())
    return chunks


def _comment_lines(post):
    return [f"- {c['author']}: {' '.join(c['body'].split())}" for c in post.get("comments", [])]


def split_comments(post, size=CHUNK_SIZE):
    chunks, current = [], []
    for line in _comment_lines(post):
        parts = split_body(line, size=size, overlap=0) if len(line) > size else [line]
        for part in parts:
            if current and len("\n".join(current + [part])) > size:
                chunks.append("\n".join(current))
                current = []
            current.append(part)
    if current:
        chunks.append("\n".join(current))
    return chunks


def post_to_chunks(post):
    """게시글(db.post_detail 형식의 dict) → chunk 목록.

    반환: [{"id": "<post_id>:<n>", "text": ..., "metadata": {...}}, ...]
    """
    head = header(post)
    body = post["body"].strip()
    comments = _comment_lines(post)
    comments_text = "\n".join(comments)

    sections = []
    if len(body) + len(comments_text) <= CHUNK_SIZE:
        text = f"본문: {body}"
        if comments:
            text += f"\n댓글:\n{comments_text}"
        sections.append(("all", text))
    else:
        sections += [("body", f"본문: {part}") for part in split_body(body)]
        sections += [("comments", f"댓글:\n{part}") for part in split_comments(post)]

    movie = post.get("movie") or {}
    chunks = []
    for i, (section, text) in enumerate(sections):
        chunks.append({
            "id": f"{post['id']}:{i}",
            "text": f"{head}\n{text}",
            "metadata": {
                # Chroma 메타데이터 값은 문자열·숫자·불리언만 된다. 그래서 태그는 쉼표로 이어 붙인다.
                "post_id": post["id"],
                "title": post["title"],
                "movie_id": movie.get("tmdb_id", 0),
                "movie_title": movie.get("title", ""),
                "tags": ",".join(post.get("tags", [])),
                "author": post["author"],
                "created_at": post.get("created_at") or "",
                "section": section,
                "chunk_index": i,
                "chunk_count": len(sections),
            },
        })
    return chunks
