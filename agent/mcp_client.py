"""동기 코드(Flask)에서 비동기 MCP 클라이언트를 쓰기 위한 연결.

문제: MCP SDK는 async/await로 동작하고, Flask 요청 처리 함수는 보통 함수다.
      요청마다 `asyncio.run()`으로 서버 프로세스를 띄웠다 닫으면 간단하지만, 매번 1~2초가 더 든다.

방법: 백그라운드 스레드 하나에 이벤트 루프를 계속 돌리고, 그 안에서 MCP 서버(stdio 하위 프로세스)와의
      연결을 한 번 열어 둔다. Flask 쪽은 `call_tool()`을 부르면
      `asyncio.run_coroutine_threadsafe()`로 일을 그 루프에 넘기고 결과를 기다린다.

    Flask 요청 스레드 ─ call_tool() ─▶ [MCP 스레드: 이벤트 루프] ─ JSON-RPC(stdio) ─▶ python -m mcp_server
                      ◀─ 결과 ─────────┘

- 처음 쓸 때 연결한다(lazy). Flask 디버그 모드의 감시 프로세스(reloader)는 요청을 받지 않으므로 서버를 띄우지 않는다.
- 서버 프로세스가 죽으면 다음 호출 때 한 번 다시 연결한다.
- 여러 요청이 동시에 와도 된다. MCP 메시지에 id가 있어서 응답을 제 요청에 맞춰 돌려준다.
- 서버의 stderr(경고, 비정상 종료 traceback)는 logs/mcp_server_stderr.log에 모은다. stdout은 JSON-RPC 통로라 쓰면 안 되고,
  stderr를 부모 콘솔로 그냥 넘기면 Jupyter처럼 진짜 파일이 아닌 stderr에서는 서버를 띄우지 못한다.
"""
import asyncio
import atexit
import os
import sys
import threading
from pathlib import Path

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
CONNECT_TIMEOUT = 30   # 서버 프로세스 시작 + initialize
CALL_TIMEOUT = 90      # tool 하나 (LLM을 쓰는 tool은 수 초, 임베딩이 느릴 때 10초 안팎)
STDERR_LOG = ROOT / "logs" / "mcp_server_stderr.log"


class MCPUnavailable(Exception):
    """MCP 서버에 연결하지 못했거나 연결이 끊겼을 때."""


class MCPConnection:
    def __init__(self, server_params=None):
        self.server_params = server_params or StdioServerParameters(
            command=sys.executable, args=[str(ROOT / "mcp_server" / "__main__.py")], cwd=str(ROOT),
            env=dict(os.environ),  # 테스트·시연에서 바꾼 환경 변수(예: TMDB 키)를 서버에도 넘긴다
        )
        self._lock = threading.Lock()
        self._loop = None
        self._client = None
        self._stop = None
        self._runner = None
        self._gen = 0

    # ---------- 연결 관리 (MCP 스레드 안에서 도는 부분) ----------

    def _ensure_loop(self):
        if self._loop is None:
            self._loop = asyncio.new_event_loop()   # Windows에서는 하위 프로세스를 다룰 수 있는 Proactor 루프
            threading.Thread(target=self._loop.run_forever, name="mcp-client", daemon=True).start()

    async def _hold_connection(self, ready):
        """연결을 열고, 닫으라는 신호가 올 때까지 열어 둔다.
        `async with`의 들어가기와 나오기는 같은 작업(task) 안에서 해야 해서 이렇게 한 함수로 붙잡아 둔다."""
        self._stop = asyncio.Event()
        STDERR_LOG.parent.mkdir(exist_ok=True)
        try:
            with open(STDERR_LOG, "a", encoding="utf-8") as errlog:
                transport = stdio_client(self.server_params, errlog=errlog)   # 서버 stderr → 로그 파일
                async with Client(transport, read_timeout_seconds=CALL_TIMEOUT) as client:
                    self._client = client
                    ready.set_result(True)
                    await self._stop.wait()
        except BaseException as err:  # noqa: BLE001  연결 실패나 서버 종료
            if not ready.done():
                ready.set_exception(err)
        finally:
            self._client = None

    async def _connect(self):
        ready = asyncio.get_running_loop().create_future()
        self._runner = asyncio.ensure_future(self._hold_connection(ready))
        await ready

    def _run(self, coro, timeout):
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout)
        except TimeoutError:
            future.cancel()
            raise

    def connect(self):
        """연결을 보장하고 (client, 세대 번호)를 돌려준다."""
        with self._lock:
            self._ensure_loop()
            if self._client is not None and self._runner is not None and not self._runner.done():
                return self._client, self._gen
            try:
                self._run(self._connect(), CONNECT_TIMEOUT)
            except Exception as err:  # noqa: BLE001
                raise MCPUnavailable(f"MCP 서버에 연결하지 못했습니다: {type(err).__name__} {err}"[:300]) from err
            self._gen += 1
            return self._client, self._gen

    def close(self, expected_gen=None):
        """연결을 닫고 서버 프로세스가 끝날 때까지 (최대 5초) 기다린다.
        expected_gen이 주어지면 다른 스레드가 이미 새로 연결한 경우에는 닫지 않는다."""
        with self._lock:
            if expected_gen is not None and self._gen != expected_gen:
                return
            if self._loop is None or self._runner is None:
                return
            stop, runner = self._stop, self._runner
            self._client = None
            self._stop = None
            self._runner = None
            if stop is not None:
                self._loop.call_soon_threadsafe(stop.set)
            try:
                asyncio.run_coroutine_threadsafe(asyncio.wait_for(asyncio.shield(runner), 5), self._loop).result(6)
            except BaseException:  # noqa: BLE001  이미 끊겨 있던 연결은 오류로 끝나 있다
                pass

    # ---------- Flask 쪽에서 부르는 함수 ----------

    def list_tools(self):
        """[{name, description, input_schema}, ...]"""
        async def go(client):
            return (await client.list_tools()).tools
        tools = self._call(go, CONNECT_TIMEOUT)
        return [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in tools]

    def call_tool(self, name, arguments):
        """(is_error, 결과 텍스트)를 돌려준다. 결과 텍스트는 서버가 만든 JSON 문자열."""
        async def go(client):
            result = await client.call_tool(name, arguments)
            return result.is_error, "".join(getattr(c, "text", "") for c in result.content)
        return self._call(go, CALL_TIMEOUT + 5)

    def _call(self, make_coro, timeout):
        for attempt in (1, 2):   # 끊겨 있으면 한 번 다시 연결
            client, gen = self.connect()
            try:
                return self._run(make_coro(client), timeout)
            except TimeoutError as err:
                raise MCPUnavailable(f"MCP 서버가 {timeout}초 안에 응답하지 않았습니다.") from err
            except Exception as err:  # noqa: BLE001  서버 프로세스가 죽어 연결이 끊긴 경우 등
                if attempt == 2:
                    raise MCPUnavailable(f"MCP 호출 중 연결 오류: {type(err).__name__} {err}"[:300]) from err
                self.close(expected_gen=gen)   # 내가 쓰던 연결만 정리하고 다음 바퀴에서 새로 연결


_shared = None
_shared_lock = threading.Lock()


def shared_connection():
    """앱 전체가 같이 쓰는 연결 하나."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = MCPConnection()
            atexit.register(_shared.close)
        return _shared
