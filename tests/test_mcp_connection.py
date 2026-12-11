"""실제 stdio 경로 확인: MCPConnection이 MCP 서버를 하위 프로세스로 띄우고, 연결을 유지하며, 끊기면 다시 붙는다.
서버 프로세스는 테스트 DB(ai_board_mcptest)를 쓰도록 환경 변수를 물려받는다. 3~6초 걸린다."""
import json

from agent.mcp_client import MCPConnection
from tests.conftest import POST_A


def test_connection_lists_calls_and_reconnects(mongo):
    conn = MCPConnection()
    try:
        names = [t["name"] for t in conn.list_tools()]
        assert len(names) == 9 and "ask_board" in names

        is_error, text = conn.call_tool("get_post", {"post_id": str(POST_A)})
        assert not is_error and json.loads(text)["title"] == "인셉션 엔딩 팽이 멈춘 건가요?"

        is_error, text = conn.call_tool("get_post", {"post_id": "abc"})
        assert is_error and json.loads(text)["error"]["code"] == "validation_error"

        conn.close()                                   # 연결을 끊어도
        is_error, text = conn.call_tool("search_posts", {"keyword": "팽이"})   # 다음 호출에서 다시 연결한다
        assert not is_error and json.loads(text)["total"] == 1
    finally:
        conn.close()
