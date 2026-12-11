"""MCP 서버를 실제 클라이언트로 띄워서 tool 목록과 호출 결과(요청·응답)를 확인하는 스크립트.

Agent나 Claude Desktop 없이도 서버가 제대로 동작하는지 볼 수 있다(과제 8절).
서버는 `python -m mcp_server`를 하위 프로세스로 띄우고 stdio로 대화한다. 실제 Agent와 같은 경로다.

실행:
    .venv\\Scripts\\python -m mcp_server.client_demo                       # tool 목록 + 미리 정한 호출 몇 개
    .venv\\Scripts\\python -m mcp_server.client_demo --list                # tool 목록과 입력 스키마만
    .venv\\Scripts\\python -m mcp_server.client_demo search_posts "{\\"keyword\\": \\"팽이\\"}"
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from mcp import Client, StdioServerParameters

ROOT = Path(__file__).resolve().parent.parent

# 인자 없이 실행하면 부르는 예시: 정상 호출, 검증 오류, 없는 글
DEMO_CALLS = [
    ("search_posts", {"keyword": "팽이", "limit": 3}),
    ("search_posts", {"days": 7, "limit": 3}),
    ("detect_duplicate", {"title": "인셉션 마지막에 팽이가 멈춘 건지 아직 헷갈립니다"}),
    ("get_now_playing", {"limit": 3}),
    ("search_posts", {"days": 0}),                       # 범위 밖 → validation_error (SDK 스키마 검증)
    ("get_post", {"post_id": "abc"}),                     # 형식 오류 → validation_error (우리 코드)
    ("get_post", {"post_id": "000000000000000000000000"}),  # 없는 글 → post_not_found
]


def server_params():
    # sys.executable: 지금 이 스크립트를 실행한 파이썬(.venv)으로 서버도 띄운다
    return StdioServerParameters(command=sys.executable, args=["-m", "mcp_server"], cwd=str(ROOT))


def show_result(name, args, result, ms):
    text = "".join(getattr(c, "text", "") for c in result.content)
    mark = "오류" if result.is_error else "성공"
    print(f"\n▶ {name}({json.dumps(args, ensure_ascii=False)})  [{mark}, {ms}ms]")
    try:
        body = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    except json.JSONDecodeError:
        body = text
    print(body if len(body) <= 1500 else body[:1500] + "\n  … (생략)")


async def main(args):
    async with Client(server_params(), read_timeout_seconds=60) as client:
        tools = (await client.list_tools()).tools
        print(f"서버에 연결했습니다. tool {len(tools)}개:")
        for t in tools:
            first_line = (t.description or "").strip().splitlines()[0]
            print(f"  - {t.name}: {first_line}")
        if args.list:
            for t in tools:
                print(f"\n[{t.name}] 입력 스키마")
                print(json.dumps(t.input_schema, ensure_ascii=False, indent=2))
            return

        calls = [(args.tool, json.loads(args.arguments))] if args.tool else DEMO_CALLS
        for name, arguments in calls:
            started = time.time()
            result = await client.call_tool(name, arguments)
            show_result(name, arguments, result, int((time.time() - started) * 1000))
    print("\n호출 기록: logs/mcp_tools.jsonl")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="MCP 서버 확인용 클라이언트")
    parser.add_argument("tool", nargs="?", help="부를 tool 이름")
    parser.add_argument("arguments", nargs="?", default="{}", help='JSON 인자, 예: "{\\"keyword\\": \\"듄\\"}"')
    parser.add_argument("--list", action="store_true", help="tool 목록과 입력 스키마만 보여 준다")
    asyncio.run(main(parser.parse_args()))
