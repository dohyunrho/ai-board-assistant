"""MCP 서버: tool 9개를 등록한다 (Day 4에 8개, Day 5에 ask_board 추가).

실행 (보통은 직접 켜지 않는다. 클라이언트가 하위 프로세스로 띄운다):
    .venv\\Scripts\\python -m mcp_server

stdio 전송에서는 표준 출력(stdout)이 MCP 메시지 통로다. 그래서 이 서버 코드에서는 print()를 쓰지 않는다.
로그는 logs/mcp_tools.jsonl(호출 기록)과 표준 오류(stderr, 예상하지 못한 오류)로만 남긴다.
"""
from mcp.server.mcpserver import MCPServer

from mcp_server.board_tools import (
    ask_board,
    create_post_draft,
    detect_duplicate,
    get_post,
    search_posts,
    summarize_thread,
    suggest_tags,
)
from mcp_server.common import log_tool_calls
from mcp_server.movie_tools import get_movie_info, get_now_playing

TOOLS = [search_posts, get_post, ask_board, summarize_thread, suggest_tags, detect_duplicate, create_post_draft,
         get_movie_info, get_now_playing]

mcp = MCPServer(
    name="movie-board",
    instructions=(
        "영화 Q&A·리뷰 게시판의 tool이다. 게시글 찾기(search_posts, get_post), 게시글 근거 질문 답변(ask_board), 댓글 요약(summarize_thread), "
        "글쓰기 보조(suggest_tags, detect_duplicate, create_post_draft), TMDB 영화 정보(get_movie_info, get_now_playing)를 제공한다. "
        "모든 tool은 읽기 전용이며 게시판에 글을 저장하지 않는다. 실패하면 {\"error\": {\"code\", \"message\"}}를 돌려준다."
    ),
    middleware=[log_tool_calls],
    log_level="WARNING",  # SDK의 INFO 로그(인자 검증 실패 등)는 우리 로그에 이미 남으므로 줄인다
)

for fn in TOOLS:
    mcp.add_tool(fn)
