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
   - `.env`가 없으면 `.env.example`을 복사해 만들고 멈춥니다. `.env`에 `TMDB_API_KEY`와 LLM 키(DEEPINFRA/GROQ/GEMINI 중 하나 이상)를 채운 뒤 다시 실행하세요.
   - MongoDB에 연결되지 않으면 켜는 방법을 알려 주고 멈춥니다.
   - 게시글이 하나도 없으면 seed 데이터를 넣습니다.
   - RAG 색인이 비었거나 게시글 수와 맞지 않거나 임베딩 모델이 바뀌었으면 다시 만듭니다.
   - 5000 포트를 이미 쓰고 있으면 다음 빈 포트를 고릅니다.
3. 서버를 켜고 브라우저를 엽니다. 끄려면 그 창에서 `Ctrl+C`를 누릅니다.

```text
실행 전 점검
  [OK] LLM 키: DEEPINFRA, GROQ, GEMINI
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
.venv\Scripts\python llm.py                         # LLM 연결 확인 (제공자별 답변 비교)
```

글과 댓글을 쓰거나 고치거나 지우면 그 글의 색인은 자동으로 갱신됩니다.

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
| `summarize_thread` | post_id* | 글과 댓글 흐름 요약, 주요 의견, 의견이 모였는지 (LLM) |
| `suggest_tags` | title*, body, max_tags(1~5) | 태그 추천. 게시판에 있는 태그 우선, 기존/새 태그 구분 (LLM) |
| `detect_duplicate` | title*, body, exclude_post_id | 비슷한 글 찾기. 임베딩 점수 0.80 이상 duplicate, 0.60 이상 related, 그 아래 new |
| `create_post_draft` | request*, movie_title | 제목·본문·태그 초안 (LLM). 저장하지 않음(`saved: false`) |
| `get_movie_info` | title*, year | TMDB 영화 정보(줄거리, 장르, 감독, 출연진, 평점)와 우리 게시판 글 수 |
| `get_now_playing` | limit(1~20) | TMDB 현재 상영작과 작품별 게시판 글 수 |

- **입력 검증 두 겹**: 타입·범위·길이는 SDK가 스키마로 막고, 공백만 있는 값·ID 형식·없는 글은 tool 안에서 막습니다.
- **오류 형식**: 어디서 실패하든 `{"error": {"code", "message"}}` + MCP `isError: true`. 코드는 `validation_error`, `unknown_tool`, `post_not_found`, `movie_not_found`, `tmdb_*`, `llm_unavailable`, `llm_bad_output`, `index_not_ready`, `internal_error`(자세한 내용은 숨김).
- **호출 로그**: `logs/mcp_tools.jsonl`에 호출마다 한 줄(시간, tool, 입력, 성공 여부, 결과 요약 또는 오류, 걸린 시간). 스키마 검증에서 막힌 호출도 남습니다.
- 자세한 설계 이유와 측정은 [Day 4 학습 문서](docs/study/day4_mcp.md)에 있습니다.

```powershell
.venv\Scripts\python -m mcp_server.client_demo                  # 서버를 띄워 tool 목록과 예시 호출(정상·오류) 출력
.venv\Scripts\python -m mcp_server.client_demo --list           # tool 목록과 입력 스키마
.venv\Scripts\python -m mcp_server.client_demo get_post "{\"post_id\": \"...\"}"
.venv\Scripts\python -m pytest                                  # tool 테스트 (requirements-dev.txt 필요)
```

테스트(`tests/`, 33개)는 LLM·TMDB·검색을 가짜로 바꾸고 테스트 전용 DB(`ai_board_mcptest`)를 썼다가 지웁니다. 키와 네트워크가 없어도 돌아갑니다.

다른 MCP 앱(예: Claude Desktop)에 붙일 때는 명령을 `<프로젝트>\.venv\Scripts\python.exe`, 인자를 `<프로젝트>\mcp_server\__main__.py`(전체 경로)로 등록하면 됩니다. 어느 폴더에서 띄워도 서버가 스스로 프로젝트 폴더로 이동하고 `.env`를 읽습니다.

seed를 새로 만들 때만 (Gemini 13회 호출):

```powershell
.venv\Scripts\python seed\generate_seed.py
```

## 학습 자료

- **학습 문서** [docs/study/](docs/study/README.md): Day마다 공부할 개념(왜 이렇게 만들었는지)을 정리한 Markdown 문서. Day 5는 예습용으로 먼저 써 두었습니다.
- **학습 노트북** `notebooks/`: 구현한 것을 직접 실행하며 확인하는 Jupyter 노트북.

### 학습 노트북 (notebooks/)

Day마다 구현한 것을 직접 실행하며 확인하는 Jupyter 노트북입니다. 실제 프로젝트 코드를 불러서 동작을 보여 주고, 왜 그렇게 만들었는지 설명과 연습 문제가 들어 있습니다.

| 노트북 | 내용 |
| --- | --- |
| [day1_board.ipynb](notebooks/day1_board.ipynb) | MongoDB 문서 구조와 인덱스, API 검증과 오류 형식, TMDB 캐시, seed 변환 |
| [day2_llm_rag.ipynb](notebooks/day2_llm_rag.ipynb) | LLM 자동 전환, tool 호출, 임베딩과 코사인 유사도, chunk 나누기, Chroma 검색 |
| [day3_rag_answer.ipynb](notebooks/day3_rag_answer.ipynb) | 글 단위 묶기, 기준선 측정, 근거 기반 프롬프트, 출처 검증, 근거 부족 두 갈래, 프롬프트 인젝션 실험, API 오류 응답 |
| [day4_mcp.ipynb](notebooks/day4_mcp.ipynb) | 함수 → tool 스키마, JSON-RPC를 stdio로 직접 보내기, tool 호출, 입력 검증 두 겹, 외부 실패를 오류 결과로, LLM tool, 호출 로그 |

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
| `DEEPINFRA_API_KEY` | DeepInfra API 키 (유료, 채팅·Agent 기본 LLM이자 임베딩) |
| `DEEPINFRA_MODEL` | 맨 앞에 쓸 DeepInfra 모델 (비우면 `deepseek-ai/DeepSeek-V4.1-Flash-1017`) |
| `GROQ_API_KEY` | Groq API 키 (무료, 첫 번째 예비 LLM) |
| `GROQ_MODEL` | 맨 앞에 쓸 Groq 모델 (비우면 `openai/gpt-oss-120b`) |
| `GEMINI_API_KEY` | Google AI Studio에서 발급한 Gemini API 키 (무료, 마지막 예비 LLM, seed 생성) |
| `GEMINI_MODEL` | 맨 앞에 쓸 Gemini 모델 (비우면 `gemini-3.5-flash`) |
| `EMBEDDING_PROVIDER` | RAG 임베딩 제공자 `deepinfra`/`gemini` (비우면 DeepInfra 키가 있을 때 deepinfra) |
| `EMBEDDING_MODEL` | RAG 임베딩 모델 (비우면 `Qwen/Qwen3-Embedding-8B` 또는 `gemini-embedding-001`). 바꾸면 `--rebuild` 필요 |
| `CHROMA_PATH` | Chroma 저장 폴더 (비우면 `chroma_data/`) |
| `LLM_CACHE` | `1`이면 같은 LLM 요청에 저장된 응답을 다시 씀 (개발용) |
| `PORT` | `run.py`가 처음 시도할 포트 (비우면 5000) |
| `ADMIN_PASSWORD` | 관리자 비밀번호. 모든 글과 댓글을 수정·삭제할 수 있음 (비밀번호 없이 넣은 seed 글 관리용). 비우면 관리자 기능 꺼짐 |

## 출처

영화 정보는 [TMDB](https://www.themoviedb.org/)에서 가져옵니다.
This product uses the TMDB API but is not endorsed or certified by TMDB.
