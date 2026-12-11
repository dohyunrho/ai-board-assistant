"""`python -m mcp_server`(프로젝트 폴더에서) 또는 `python <프로젝트>/mcp_server/__main__.py`(어디서든)로
실행하면 stdio MCP 서버가 켜진다.

클라이언트(로컬 확인 스크립트, Day 5 Agent, Claude Desktop 같은 MCP 앱)가 이 명령을 하위 프로세스로 띄우고
표준 입출력으로 JSON-RPC 메시지를 주고받는다. 사람이 직접 켜면 입력을 기다리며 멈춰 있는 것이 정상이다.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)  # logs/, chroma_data/ 같은 상대 경로가 어디서 띄워도 같은 곳을 가리키게
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from mcp_server.server import mcp  # noqa: E402

if __name__ == "__main__":
    mcp.run()  # 기본 전송 방식은 stdio
