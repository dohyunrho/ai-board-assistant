# ai-board-assistant

영화 Q&A·리뷰 게시판에 AI 도우미(RAG, MCP, Agent)를 붙이는 프로젝트입니다.
설계 결정과 진행 계획은 [docs/plan.md](docs/plan.md)에 있습니다.

## 실행 방법

필요한 것: Python 3.12, 로컬 MongoDB(27017 포트)

**탐색기에서 `start.bat`을 더블클릭**하거나 PowerShell에서:

```powershell
.\start.bat
```

`start.bat`이 하는 일:
1. 가상환경 `.venv`가 없으면 만들고 패키지를 설치합니다(처음 한 번, 1~2분). `requirements.txt`가 바뀌면 다시 맞춥니다.
2. `run.py`가 실행 전 점검을 합니다.
   - `.env`가 없으면 `.env.example`을 복사해 만들고 멈춥니다. `.env`에 `TMDB_API_KEY`와 `DEEPINFRA_API_KEY`를 채운 뒤 다시 실행하세요.
   - MongoDB에 연결되지 않으면 켜는 방법을 알려 주고 멈춥니다.
   - 게시글이 하나도 없으면 seed 데이터를 넣습니다.
   - RAG 색인이 비었거나 게시글 수와 맞지 않거나 임베딩 모델이 바뀌었으면 다시 만듭니다.
   - 5000 포트를 이미 쓰고 있으면 다음 빈 포트를 고릅니다.
3. 서버를 켜고 브라우저를 엽니다. 끄려면 그 창에서 `Ctrl+C`를 누릅니다.

```text
실행 전 점검
  [OK] LLM 키: DEEPINFRA
  [OK] MongoDB 연결 (DB: ai_board)
  [OK] 게시글 34개
  [OK] RAG 색인 (글 34개, chunk 57개, Qwen/Qwen3-Embedding-8B)

서버를 켭니다: http://localhost:5000   (끄려면 이 창에서 Ctrl+C)
```

옵션: `.\start.bat --port 5050`(포트 지정), `--no-browser`(브라우저 안 열기), `--skip-index`(색인 점검 건너뛰기).
가상환경이 이미 있으면 `.venv\Scripts\python run.py`로 점검과 실행만 할 수도 있습니다. 점검 없이 바로 켜려면 `.venv\Scripts\python app.py`.

### 따로 실행하는 명령

seed 데이터 넣기 (`seed/posts.json`에 게시글 33개가 들어 있습니다):

```powershell
.venv\Scripts\python seed\load_seed.py           # 게시글이 비어 있을 때만
.venv\Scripts\python seed\load_seed.py --reset   # 기존 게시글을 지우고 다시
```

RAG 색인 만들기 (seed를 넣은 뒤 한 번, 임베딩 모델을 바꿨을 때도):

```powershell
.venv\Scripts\python -m rag.index --rebuild       # 전체 색인
.venv\Scripts\python -m rag.index "인셉션 결말"     # 검색해 보기
.venv\Scripts\python llm.py                         # LLM 연결 확인 (채팅 답변과 임베딩 차원)
```

글과 댓글을 쓰거나 고치거나 지우면 그 글의 색인은 백그라운드 큐에서 자동으로 갱신됩니다(저장 응답은 색인을 기다리지 않습니다).

게시판 목록(`/`)에서는 제목·본문·댓글 검색(`/?q=`, 띄어 쓴 단어가 모두 들어 있는 글)과 많이 쓰인 태그 12개로 거르기를 할 수 있습니다(`GET /api/posts?q=&tag=`, `GET /api/posts/tags`).

글과 댓글은 쓸 때 정한 비밀번호로 수정·삭제합니다(로그인이 없어서). seed 글은 비밀번호가 없으므로 `.env`의 `ADMIN_PASSWORD`로만 고칠 수 있습니다.

게시글을 근거로 답하기 (화면은 http://localhost:5000/assistant):

```powershell
.venv\Scripts\python -m rag.answer "인셉션 마지막 팽이는 멈춘 건가요?"
```

## RAG 구현 방식

질문 → 임베딩해서 chunk 10개 검색 → 글 단위로 묶기(글마다 최고 점수) → 기준선 0.6 미만 버리기 → 상위 4개 글을 `[1]`~`[4]` 번호로 프롬프트에 넣기 → LLM 답변 → 출처 번호를 실제 게시글(ID, 제목)로 바꾸고 없는 번호는 지우기.

- **근거 부족은 두 번 거릅니다.** 기준선을 넘는 글이 없으면 LLM을 부르지 않고 "게시판에 관련 글이 없습니다."라고 답합니다. 글은 찾았지만 답이 없으면 LLM이 같은 문장으로 답하고, 코드가 그 문장을 알아봐 `insufficient: true`로 표시합니다.
- 기준선 0.6은 질문 20개(답 있음 12, 주제만 같음 4, 무관 4)로 정했습니다. 답 있는 질문 12/12 통과, 무관 4/4 차단, 주제만 같은 질문은 검색 단계 2 + 생성 단계 2로 4/4 모두 "없다"고 답했습니다.
- 게시글 속 명령(간접 프롬프트 인젝션)은 프롬프트 규칙으로 따르지 말라고 하고, 출처 번호 검증과 화면의 HTML 이스케이프는 코드로 합니다.
- 코드: `rag/documents.py`(chunk), `rag/index.py`(색인·검색), `rag/answer.py`(답변), `api/rag.py`(`POST /api/rag/ask`). 자세한 이유와 측정은 [Day 3 학습 문서](docs/study/day3_rag_answer.md)에 있습니다.

## MCP 서버와 tool

`mcp_server/`는 공식 Python SDK(`mcp` 2.3.0의 `MCPServer`)로 만든 stdio MCP 서버입니다. 모든 tool은 **읽기 전용**이고 게시판에 글을 저장하지 않습니다.

| tool | 입력 (*필수) | 하는 일 |
| --- | --- | --- |
| `search_posts` | keyword, tag, movie_id, days(1~365), limit(1~30) | 조건으로 글 목록 찾기(최신순). 본문은 앞 100자만, 많이 쓰인 태그 5개 |
| `get_post` | post_id* | 글 하나의 본문과 댓글 전체 |
| `ask_board` | question*, movie_id | 게시글을 근거로 답하기 (Day 3 RAG). 답, 근거 부족 여부, 출처 글 |
| `summarize_thread` | post_id* | 글과 댓글 흐름 요약, 주요 의견, 의견이 모였는지 (LLM) |
| `suggest_tags` | title*, body, max_tags(1~5) | 태그 추천. 게시판에 있는 태그 우선, 기존/새 태그 구분 (LLM) |
| `detect_duplicate` | title*, body, exclude_post_id | 비슷한 글 찾기. 임베딩 점수 0.80 이상 duplicate, 0.60 이상 related, 그 아래 new |
| `create_post_draft` | request*, movie_title | 제목·본문·태그 초안 (LLM). 저장하지 않음(`saved: false`) |
| `get_movie_info` | title*, year | TMDB 영화 정보(줄거리, 장르, 개봉일, 상영 시간, 감독, 출연진, 평점)와 우리 게시판 글 수. 한국어 줄거리가 비어 있으면 영어 줄거리 |
| `get_now_playing` | limit(1~20) | TMDB 현재 상영작과 작품별 게시판 글 수 |

(9개. `ask_board`는 Day 5에 Agent가 RAG를 쓸 수 있도록 추가했습니다.)

- **입력 검증 두 겹**: 타입·범위·길이는 SDK가 스키마로 막고, 공백만 있는 값·ID 형식·없는 글은 tool 안에서 막습니다.
- **오류 형식**: 어디서 실패하든 `{"error": {"code", "message"}}` + MCP `isError: true`. 코드는 `validation_error`, `unknown_tool`, `post_not_found`, `movie_not_found`, `tmdb_*`, `llm_unavailable`, `llm_bad_output`, `index_not_ready`, `internal_error`(자세한 내용은 숨김).
- **호출 로그**: `logs/mcp_tools.jsonl`에 호출마다 한 줄(시간, tool, 입력, 성공 여부, 결과 요약 또는 오류, 걸린 시간). 스키마 검증에서 막힌 호출도 남습니다.
- 자세한 설계 이유와 측정은 [Day 4 학습 문서](docs/study/day4_mcp.md)에 있습니다.

```powershell
.venv\Scripts\python -m mcp_server.client_demo                  # 서버를 띄워 tool 목록과 예시 호출(정상·오류) 출력
.venv\Scripts\python -m mcp_server.client_demo --list           # tool 목록과 입력 스키마
.venv\Scripts\python -m mcp_server.client_demo get_post "{\"post_id\": \"...\"}"
.venv\Scripts\python -m pytest                                  # 전체 테스트 (requirements-dev.txt 필요)
```

테스트(`tests/`, 78개)는 LLM·TMDB·검색을 가짜로 바꾸고 테스트 전용 DB(`ai_board_mcptest`)를 썼다가 지웁니다. 키와 네트워크가 없어도 돌아갑니다(MongoDB는 필요).

다른 MCP 앱(예: Claude Desktop)에 붙일 때는 명령을 `<프로젝트>\.venv\Scripts\python.exe`, 인자를 `<프로젝트>\mcp_server\__main__.py`(전체 경로)로 등록하면 됩니다. 어느 폴더에서 띄워도 서버가 스스로 프로젝트 폴더로 이동하고 `.env`를 읽습니다.

seed를 새로 만들 때만 (Gemini 13회 호출):

```powershell
.venv\Scripts\python seed\generate_seed.py
```

## Agent

`agent/runner.py`의 Agent는 요청을 분류하고, 그 유형에 맞는 MCP tool을 LLM이 골라 부르게 한 뒤, 결과를 종합해 답합니다.
Flask는 MCP 서버(`mcp_server/__main__.py`)를 stdio 하위 프로세스로 **하나 띄워 두고** 계속 씁니다(`agent/mcp_client.py`, 앱이 켜질 때 미리 연결).

```
요청 ─▶ ① 분류 (LLM, JSON 모드) → 유형 → 그 유형의 tool 목록과 안내
     ─▶ ② 루프 (최대 4차례)  LLM ─ tool 요청 ─▶ 검사(형식·허용·중복) ─▶ MCP로 동시에 실행 ─▶ 결과를 대화에 붙임
                               └ tool 요청 없음 ─▶ 최종 답변
     ─▶ ③ 4차례를 다 쓰면 tool 없이 "지금까지로 답하라" 1회
     ─▶ ④ 사용한 tool·실패 목록은 실행 기록에서 코드가 만들어 답 뒤에 붙임 → logs/agent_runs.jsonl
```

| 요청 유형 | 쓸 수 있는 tool |
| --- | --- |
| 게시판 질문 답변 | `ask_board`, `search_posts`, `get_post`, `get_movie_info` |
| 중복 글 확인 | `detect_duplicate`, `get_post`, `suggest_tags`, `create_post_draft` |
| 글쓰기 보조 | `create_post_draft`, `suggest_tags`, `get_movie_info`, `detect_duplicate` |
| 댓글 요약 | `search_posts`, `get_post`, `summarize_thread` |
| 주간 리포트 | `search_posts`, `get_now_playing`, `get_movie_info` |
| 기타 | 9개 모두 |

- **최소 1회 tool 호출**: tool을 한 번도 부르지 않은 동안은 `tool_choice="required"`. 그래도 바로 답하면 그 답을 대화에 넣고 "먼저 tool을 부르라"고 한 번 더 요청합니다.
- **최대 반복**: tool을 부를 수 있는 차례 4번, 한 차례에 tool 6개까지. 한도에 닿으면 지금까지의 결과로 답하고 `max_steps`를 실패 목록에 남깁니다.
- **같은 tool 반복 방지**: tool 이름 + 입력값(키 순서 무시)이 같은 호출은 실행하지 않고 "이미 호출했다"고 LLM에 알립니다. 입력이 다르면 같은 tool도 부릅니다(상영작마다 `search_posts`).
- **실패 처리**: tool 오류는 LLM에 그대로 보여 주고, 입력 오류면 고쳐 한 번 다시, 외부 서비스 오류(TMDB 등)면 다시 부르지 않고 다른 tool로 할 수 있는 만큼 답합니다. 최종 답변 끝에 `[확인하지 못한 것]`과 `[사용한 tool]`을 코드가 붙입니다.
- **안전**: Agent가 쓰는 tool은 모두 읽기 전용이라 글을 저장·수정·삭제할 수 없습니다. 게시글 속 지시는 따르지 않도록 프롬프트로 막고, 화면은 답을 HTML 이스케이프한 뒤 마크다운 일부만 표시합니다.

### API

`POST /api/agent/run`

```json
{"request": "작성 중인 이 글 올려도 될까?", "draft": {"title": "...", "body": "..."}, "post_id": null}
```

- `request` 1~500자(필수), `draft`는 작성 중인 글(제목 100자, 본문 5,000자, 둘 중 하나는 있어야), `post_id`는 보고 있는 글.
- 응답: `type`, `type_label`, `answer`(LLM 답), `final_answer`(실패·사용한 tool을 붙인 답), `used_tools`, `failures`, `steps`(차례별 tool 호출 기록), `artifacts`(tool별 마지막 성공 결과), `stopped_reason`, `llm_calls`, `latency_ms`, `run_id`.
- 오류: 입력이 틀리면 400 `validation_error`, MCP 서버를 띄우지 못하면 503 `mcp_unavailable`. LLM 호출이 실패하면 200에 `status: "failed"`와 이유.

### 화면

| 화면 | 기능 |
| --- | --- |
| 글쓰기 `/write` **올리기 전 점검** (통합 시나리오) | 작성 중인 글로 Agent 실행 → 중복 판정(duplicate/related/new)과 관련 글 링크, 새 글/댓글 제안, 개선된 제목·추천 태그와 [적용] 버튼, 사용한 tool, 실행 과정. 글 수정 중이면 그 글의 ID도 넘겨 자기 글이 중복으로 잡히지 않게 함(`exclude_post_id`) |
| 게시글 `/posts/<id>` **토론 요약 [요약 보기]** | 보고 있는 글 ID를 넘겨 댓글 흐름 요약 |
| AI 도우미 `/assistant` | "게시글에서 찾기"(RAG)와 "에이전트에게 묻기"(Agent) 중 선택. Agent는 예시 질문 버튼 제공 (`/assistant?mode=agent`) |

화면의 판정 배지, 관련 글, 제목, 태그는 LLM 답이 아니라 tool 결과(`artifacts`)로 그립니다. [적용]은 입력칸만 바꾸고 저장은 사용자가 직접 합니다.

```powershell
.venv\Scripts\python -m agent.runner "요즘 상영작 중에 우리 게시판 반응 좋은 거 뭐야?"   # 터미널에서 Agent 실행 (차례별 tool 호출 출력)
```

### 테스트 질문 5개와 결과

2026-12-11, DeepSeek V4.1 Flash와 TMDB로 실행한 결과입니다(Agent 답은 실행마다 조금씩 달라집니다).

| # | 요청 | 분류 | tool 흐름 (차례) | LLM | 시간 |
| --- | --- | --- | --- | --- | --- |
| 1 | 곡성에서 무명은 결국 어떤 존재로 보는 사람이 많아? 감독이 누군지도 알려줘 | 게시판 질문 답변 | 1: `ask_board` + `get_movie_info` | 3회 | 13.5초 |
| 2 | 인셉션 마지막 장면에서 팽이가 계속 도는 건지 멈추는 건지 아직 헷갈립니다. 이 질문을 게시판에 올려도 될까요? | 중복 글 확인 | 1: `detect_duplicate` + `suggest_tags` + `create_post_draft` | 3회 | 8.9초 |
| 3 | 듄 파트 3 보기 전에 1, 2편 중 뭘 복습하면 좋을지 묻는 글을 쓰고 싶어. 제목이랑 본문, 태그 만들어줘 | 글쓰기 보조 | 1: `get_movie_info` ×3 → 2: `create_post_draft` → 3: `suggest_tags` | 5회 | 14.4초 |
| 4 | 인셉션 팽이 쓰러진 거 맞냐는 글, 댓글 의견 정리해줘 | 댓글 요약 | 1: `search_posts` → 2: `summarize_thread` | 4회 | 8.2초 |
| 5 | 요즘 상영작 중에 우리 게시판 반응 좋은 거 뭐야? | 주간 리포트 | 1: `get_now_playing` → 2: `search_posts` ×3 | 4회 | 8.1초 |

결과 요약:
1. 게시판에서는 무명을 "마을을 지키려는 수호신/토착신"으로 보는 쪽이 많지만 악신·방관자라는 반론도 있어 결론은 하나가 아니라고 답했습니다. 근거로 「곡성 결말 볼 때마다 무명이 진짜 수호신인지 악령인지 헷갈립니다」, 「곡성 인물별 상징과 결말 구조에 대한 개인적인 정리」를 인용했고, 감독 나홍진, 2016-05-12 개봉, 156분, 출연진은 TMDB에서 가져왔습니다.
2. 판정 **duplicate**(「마지막 장면 팽이 돌아가는 거 꿈인지 현실인지 진짜 모르겠네요」 0.886, 「인셉션 엔딩에서 팽이 쓰러진 거 맞나요?」 0.862). 새 글보다 첫 번째 글에 댓글로 묻기를 권하고, 그래도 쓴다면 쓸 제목 "인셉션 마지막 팽이 장면, 다들 어떻게 해석하시나요?"와 태그 5개(기존 4 + 새 '인셉션')를 냈습니다.
3. 듄 세 편의 개봉일·러닝타임을 TMDB로 확인한 뒤 초안(제목 "듄 파트 3 보기 전에 1편·2편 중 뭘 복습해야 할까요?", 본문, 태그 5개)을 만들고 "저장되지 않았다"고 알렸습니다.
4. 키워드로 글을 찾아 댓글 6개를 요약: "현실이다" 쪽 근거(팽이 소리, 마이클 케인 인터뷰 언급, 결혼반지 토템설)가 더 많지만 "꿈이다" 반론도 있어 완전히 결론 나지 않았다고 정리했습니다.
5. 상영작 10편 중 게시판 글이 있는 3편을 비교해 「헝거게임 50번째 추첨의 날」(글 3·댓글 9, 관람 후기 중심)이 가장 반응이 좋고, 「어벤져스: 둠스데이」(2·7)와 「듄: 파트 3」(2·5)은 개봉 전 기대·예매 글이라고 답했습니다. 글·댓글 수는 DB와 대조해 일치합니다.

**실패 시연**: TMDB 키를 틀리게 넣고 5번을 실행하면 `get_now_playing`이 `tmdb_unauthorized`로 실패 → 다시 부르지 않고 `search_posts(days=7)`로 최근 7일 동향을 답하며, 상영 여부는 확인하지 못했다고 씁니다. 답 끝에는 `[확인하지 못한 것] get_now_playing: TMDB API 키가 올바르지 않습니다.`와 `[사용한 tool] get_now_playing (실패), search_posts`가 붙습니다.

5개 모두 분류가 맞았고 4차례 한도 안에서 끝났으며 막힌 중복 호출은 없었습니다. 설계 이유, 고친 점과 남은 약점은 [Day 5 학습 문서](docs/study/day5_agent.md)에 있습니다.

### 로그

| 파일 | 한 줄 = |
| --- | --- |
| `logs/agent_runs.jsonl` | Agent 실행 한 번 (요청, 분류, 차례별 tool 호출, 실패, 사용한 tool, LLM 호출 수, 걸린 시간, 답) |
| `logs/mcp_tools.jsonl` | MCP tool 호출 한 번 |
| `logs/llm_calls.jsonl` | LLM 호출 한 번 (제공자, 모델, 토큰, 실패) |
| `logs/mcp_server_stderr.log` | MCP 서버 프로세스의 경고·오류 출력 |

## 학습 자료

- **학습 문서** [docs/study/](docs/study/README.md): Day마다 공부할 개념(왜 이렇게 만들었는지)을 정리한 Markdown 문서.
- **학습 노트북** `notebooks/`: 구현한 것을 직접 실행하며 확인하는 Jupyter 노트북.

### 학습 노트북 (notebooks/)

Day마다 구현한 것을 직접 실행하며 확인하는 Jupyter 노트북입니다. 실제 프로젝트 코드를 불러서 동작을 보여 주고, 왜 그렇게 만들었는지 설명과 연습 문제가 들어 있습니다.

| 노트북 | 내용 |
| --- | --- |
| [day1_board.ipynb](notebooks/day1_board.ipynb) | MongoDB 문서 구조와 인덱스, API 검증과 오류 형식, TMDB 캐시, seed 변환 |
| [day2_llm_rag.ipynb](notebooks/day2_llm_rag.ipynb) | LLM 호출과 실패 처리(`LLMError`), tool 호출, 임베딩과 코사인 유사도, chunk 나누기, Chroma 검색, 색인 갱신(백그라운드 큐) |
| [day3_rag_answer.ipynb](notebooks/day3_rag_answer.ipynb) | 글 단위 묶기, 기준선 측정, 근거 기반 프롬프트, 출처 검증, 근거 부족 두 갈래, 프롬프트 인젝션 실험, API 오류 응답 |
| [day4_mcp.ipynb](notebooks/day4_mcp.ipynb) | 함수 → tool 스키마, JSON-RPC를 stdio로 직접 보내기, tool 호출, 입력 검증 두 겹, 외부 실패를 오류 결과로, LLM tool, 호출 로그 |
| [day5_agent.ipynb](notebooks/day5_agent.ipynb) | MCP 연결과 function 선언, 요청 분류, 가짜 LLM으로 루프 들여다보기, 중복 호출 막기와 최대 반복, 통합 시나리오, 상영작 반응, TMDB 실패 시연, 실행 로그 |

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt   # 처음 한 번
.venv\Scripts\python -m jupyter notebook notebooks
```

VS Code에서 열 때는 오른쪽 위 커널 선택에서 `.venv`의 Python을 고르면 됩니다. 실제 DB는 읽기만 하고, 쓰기 실습은 별도 DB에서 한 뒤 지웁니다.

## 환경 변수

| 이름 | 설명 |
| --- | --- |
| `MONGO_URI` | MongoDB 주소 (기본 `mongodb://localhost:27017`) |
| `MONGO_DB` | 데이터베이스 이름 (기본 `ai_board`) |
| `TMDB_API_KEY` | TMDB v3 API 키 또는 읽기 액세스 토큰 |
| `DEEPINFRA_API_KEY` | DeepInfra API 키 (채팅·Agent 및 RAG 임베딩) |
| `DEEPINFRA_MODEL` | 채팅 모델 (비우면 `deepseek-ai/DeepSeek-V4.1-Flash-1017`) |
| `EMBEDDING_MODEL` | RAG 임베딩 모델 (비우면 `Qwen/Qwen3-Embedding-8B`). 바꾸면 `--rebuild` 필요 |
| `GEMINI_API_KEY` | (선택) `seed/generate_seed.py`로 seed 데이터를 새로 생성할 때만 사용 |
| `GEMINI_MODEL` | (선택) seed 생성용 Gemini 모델 (비우면 `gemini-3.5-flash`) |
| `CHROMA_PATH` | Chroma 로컬 저장 폴더 (비우면 `chroma_data/`) |
| `CHROMA_URL` | 선택: 별도 Chroma 서버 주소(예: `http://localhost:8000`). 비우면 로컬 `CHROMA_PATH`를 쓰며 프로세스 간 변경은 `.index_version`으로 자동 동기화 |
| `LLM_CACHE` | `1`이면 같은 LLM 요청에 저장된 응답을 다시 씀 (개발용) |
| `PORT` | `run.py`가 처음 시도할 포트 (비우면 5000) |
| `ADMIN_PASSWORD` | 관리자 비밀번호. 모든 글과 댓글을 수정·삭제할 수 있음 (비밀번호 없이 넣은 seed 글 관리용). 비우면 관리자 기능 꺼짐 |

## 출처

영화 정보는 [TMDB](https://www.themoviedb.org/)에서 가져옵니다.
This product uses the TMDB API but is not endorsed or certified by TMDB.
