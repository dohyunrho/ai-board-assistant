# Day 4 학습 문서: MCP 서버와 tool 설계

> **예습 문서입니다.** Day 4 구현 전에 개념을 먼저 익히기 위해 썼습니다. 구현이 끝나면 실제 코드 위치와 결과를 채우고, 노트북 `day4_*.ipynb`를 추가합니다.

## 이 날 만드는 것 (계획, `docs/plan.md` 3절)
- FastMCP(공식 Python SDK)로 만든 MCP 서버와 필수 tool 8개:
  `search_posts`, `get_post`, `summarize_thread`, `suggest_tags`, `detect_duplicate`, `create_post_draft`, `get_movie_info`, `get_now_playing`
- 모든 tool 공통: 입력값 검증, 오류 응답 형식 통일, 호출 로그
- 로컬 스크립트로 `list_tools`와 tool 호출 확인, `tests/`에서 가짜 LLM으로 테스트

## 이 날 배우는 것

| # | 개념 |
| --- | --- |
| 1 | MCP가 해결하는 문제 |
| 2 | 구성 요소: 호스트, 클라이언트, 서버 |
| 3 | 서버가 제공하는 것: tools, resources, prompts |
| 4 | 통신: JSON-RPC와 전송 방식(stdio) |
| 5 | FastMCP로 tool 만들기 |
| 6 | 좋은 tool 설계 |
| 7 | 입력값 검증과 오류 응답 |
| 8 | 호출 로그 |
| 9 | 테스트: pytest와 가짜(mock) |

---

## 1. MCP가 해결하는 문제

- LLM 앱마다 tool을 붙이는 방법이 제각각이면, "게시글 검색 tool"을 앱마다 다시 만들어야 합니다.
- **MCP(Model Context Protocol)** 는 "LLM 앱이 외부 도구·데이터에 붙는 방법"을 표준으로 정한 프로토콜입니다. USB처럼, 한 번 MCP 서버로 만들어 두면 MCP를 지원하는 어떤 앱(Claude Desktop, IDE, 우리 Agent)에서도 쓸 수 있습니다.
- Day 2의 function calling과의 관계:
  - function calling = **LLM과 우리 코드 사이**의 약속(어떤 tool을 부를지 LLM이 요청).
  - MCP = **우리 코드(클라이언트)와 tool 제공자(서버) 사이**의 약속(tool 목록 조회, 실행).
  - Day 5 Agent는 둘을 잇습니다: MCP 서버에서 tool 목록을 받아 → function 선언으로 바꿔 LLM에 주고 → LLM의 요청을 MCP 호출로 실행.

---

## 2. 구성 요소

```
호스트(Host)  : 사용자가 쓰는 앱. 우리는 Flask 앱의 Agent
  └ 클라이언트(Client) : 호스트 안에서 MCP 서버 하나와 연결을 맺는 부분
        │  MCP (JSON-RPC 메시지)
        ▼
서버(Server)  : tool을 제공하는 프로그램. 우리 mcp_server/
```
- 클라이언트 하나는 서버 하나와 연결합니다. 호스트는 여러 클라이언트를 가질 수 있습니다(여러 서버에 동시에 연결).

---

## 3. 서버가 제공하는 것

| 종류 | 누가 고르나 | 예 |
| --- | --- | --- |
| **tools** | 모델(LLM)이 필요할 때 호출 | `search_posts`, `get_now_playing` |
| resources | 앱이나 사용자가 골라 맥락으로 첨부 | 게시글 원문, 설정 파일 |
| prompts | 사용자가 골라 쓰는 프롬프트 템플릿 | "댓글 요약" 템플릿 |

과제 핵심은 **tools**입니다.

---

## 4. 통신: JSON-RPC와 전송 방식

- 메시지는 **JSON-RPC 2.0** 형식입니다: 요청에는 `id`, `method`, `params`, 응답에는 같은 `id`와 `result` 또는 `error`.
- 주요 흐름: `initialize`(서로 기능 확인) → `tools/list`(tool 목록) → `tools/call`(실행).
- 전송 방식:
  - **stdio**: 클라이언트가 서버를 **하위 프로세스로 실행**하고 표준 입출력으로 메시지를 주고받습니다. 로컬에서 가장 간단합니다.
  - Streamable HTTP: 서버를 웹 서버처럼 띄우고 HTTP로 주고받습니다. 원격 서버에 씁니다.
- stdio에서 주의: 서버가 `print()`로 표준 출력에 아무거나 쓰면 **프로토콜 메시지가 깨집니다.** 로그는 파일이나 표준 오류(stderr)로 씁니다.

---

## 5. FastMCP로 tool 만들기

공식 Python SDK의 FastMCP는 함수에 데코레이터를 붙여 tool을 만듭니다(모양 예시).

```python
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("movie-board")

@mcp.tool()
def get_post(post_id: str) -> dict:
    """게시글 ID로 본문과 댓글을 가져온다."""
    ...

if __name__ == "__main__":
    mcp.run()          # 기본은 stdio
```
- **타입 힌트 → 입력 스키마**: `post_id: str`이 JSON Schema로 바뀌어 `tools/list`에 실립니다. LLM은 이것을 보고 인자를 만듭니다.
- **docstring → tool 설명**: LLM이 tool을 고를 때 읽는 문장입니다. 대충 쓰면 LLM이 잘못 고릅니다.

클라이언트 쪽(로컬 확인 스크립트, Day 5 Agent)은 대략 이런 흐름입니다.
```python
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

params = StdioServerParameters(command="python", args=["-m", "mcp_server"])
async with stdio_client(params) as (read, write):
    async with ClientSession(read, write) as session:
        await session.initialize()
        tools = await session.list_tools()
        result = await session.call_tool("get_post", {"post_id": "..."})
```
- MCP SDK는 **비동기(async/await)** 입니다. Flask(동기)에서 부를 때 어떻게 이을지가 Day 5의 설계 포인트입니다.

---

## 6. 좋은 tool 설계

- **한 가지 일만**: `search_posts`는 찾기만, `get_post`는 하나 가져오기만. 큰 만능 tool은 LLM이 언제 써야 할지 헷갈립니다.
- **이름과 설명을 구체적으로**: "검색" 대신 "키워드·태그·기간으로 게시글 목록을 찾는다. 본문은 주지 않는다. 본문이 필요하면 get_post를 쓴다."
- **결과는 작게**: 검색 결과에 본문 전체를 넣으면 토큰이 폭증합니다. 목록에는 id·제목·요약, 자세한 내용은 별도 tool로.
- **읽기 tool과 쓰기 tool 구분**: `create_post_draft`는 "초안"만 만들고 실제 저장은 하지 않습니다. LLM이 사용자 확인 없이 글을 올리지 않게 하는 안전장치입니다.
- **기존 코드 재사용**: `detect_duplicate`는 Day 2·3의 RAG 검색을, `get_movie_info`는 `tmdb.py`를 그대로 씁니다. tool은 얇은 껍데기가 이상적입니다.

---

## 7. 입력값 검증과 오류 응답

- LLM이 만든 인자는 **믿으면 안 되는 입력**입니다(사용자 입력과 같은 급). 빈 문자열, 음수 기간, 존재하지 않는 ID, 지나치게 큰 limit 등을 검사합니다.
- 오류는 **예외로 서버를 죽이지 않고, 결과로 돌려줍니다.** MCP의 tool 결과에는 `isError` 표시가 있어서, "실행은 됐지만 실패했다"를 LLM에게 알릴 수 있습니다. LLM은 이 메시지를 읽고 인자를 고쳐 다시 시도하거나 사용자에게 이유를 말합니다.
- 오류 내용은 Day 1의 형식과 맞춥니다: `{"code": "validation_error", "message": "days는 1~30 사이여야 합니다."}`. 메시지는 **LLM이 읽고 고칠 수 있게** 구체적으로 씁니다.
- 외부 API 실패(TMDB 키 오류, 한도, 네트워크)도 같은 형식으로. 이 실패를 Agent가 최종 답변에 반영하는 시연이 과제 요구입니다.

---

## 8. 호출 로그

tool마다 한 줄씩(JSON Lines) 남깁니다.
```json
{"time": "...", "tool": "search_posts", "input": {"keyword": "듄", "days": 7},
 "ok": true, "result_count": 2, "latency_ms": 12}
```
- 실패면 `ok: false`와 오류 코드·메시지.
- 결과 전체를 남기면 로그가 커지므로 요약(개수, 앞부분)만 남기는 것도 방법입니다.
- 키나 개인 정보가 로그에 들어가지 않게 주의합니다.

---

## 9. 테스트: pytest와 가짜(mock)

- **pytest**: `test_`로 시작하는 함수를 찾아 실행합니다. `assert`로 기대값을 확인합니다.
- tool마다 최소 세 가지 경우를 테스트합니다(계획):
  1. 정상 입력 → 기대한 결과
  2. 잘못된 입력 → 검증 오류
  3. 외부 실패 → 정해진 오류 응답
- **가짜(mock)를 쓰는 이유**: 테스트가 실제 LLM·TMDB를 부르면 느리고, 돈이 들고, 매번 결과가 달라 테스트가 불안정해집니다. 그래서 "이 입력이면 이 응답"을 돌려주는 가짜로 바꿔 끼웁니다(`unittest.mock.patch`, pytest의 `monkeypatch`).
- DB가 필요한 테스트는 Day 1 노트북처럼 **별도 테스트 DB**를 쓰고 끝나면 지웁니다(pytest fixture로 준비·정리를 자동화).

---

## 하루 정리: 스스로 설명해 보기
1. function calling과 MCP가 각각 무엇과 무엇 사이의 약속인지.
2. stdio 전송에서 `print()`를 쓰면 안 되는 이유.
3. tool 설명(docstring)이 왜 프롬프트만큼 중요한지.
4. tool 오류를 예외 대신 결과(`isError`)로 돌려주는 이유.
5. 테스트에서 실제 LLM을 부르지 않는 이유 세 가지.

## 더 읽을거리
- MCP 공식 문서: https://modelcontextprotocol.io/
- MCP Python SDK: https://github.com/modelcontextprotocol/python-sdk
- pytest 시작하기: https://docs.pytest.org/en/stable/getting-started.html
