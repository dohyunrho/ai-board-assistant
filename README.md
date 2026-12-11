# ai-board-assistant

영화 Q&A·리뷰 게시판에 AI 도우미(RAG, MCP, Agent)를 붙이는 프로젝트입니다.
설계 결정과 진행 계획은 [docs/plan.md](docs/plan.md)에 있습니다.

## 실행 방법

필요한 것: Python 3.12, 로컬 MongoDB(27017 포트)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env   # 그다음 .env에 TMDB_API_KEY, GEMINI_API_KEY를 채운다
.venv\Scripts\python app.py
```

브라우저에서 http://localhost:5000 을 엽니다.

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

새 글이나 댓글을 저장하면 그 글의 색인은 자동으로 갱신됩니다.

seed를 새로 만들 때만 (Gemini 13회 호출):

```powershell
.venv\Scripts\python seed\generate_seed.py
```

## 환경 변수

| 이름 | 설명 |
| --- | --- |
| `MONGO_URI` | MongoDB 주소 (기본 `mongodb://localhost:27017`) |
| `MONGO_DB` | 데이터베이스 이름 (기본 `ai_board`) |
| `TMDB_API_KEY` | TMDB v3 API 키 또는 읽기 액세스 토큰 |
| `GROQ_API_KEY` | Groq API 키 (채팅·Agent 기본 LLM) |
| `GROQ_MODEL` | 맨 앞에 쓸 Groq 모델 (비우면 `openai/gpt-oss-120b`) |
| `GEMINI_API_KEY` | Google AI Studio에서 발급한 Gemini API 키 (예비 LLM, seed 생성) |
| `GEMINI_MODEL` | 맨 앞에 쓸 Gemini 모델 (비우면 `gemini-3.5-flash`) |
| `EMBEDDING_MODEL` | RAG 임베딩 모델 (비우면 `gemini-embedding-001`) |
| `CHROMA_PATH` | Chroma 저장 폴더 (비우면 `chroma_data/`) |
| `LLM_CACHE` | `1`이면 같은 LLM 요청에 저장된 응답을 다시 씀 (개발용) |

## 출처

영화 정보는 [TMDB](https://www.themoviedb.org/)에서 가져옵니다.
This product uses the TMDB API but is not endorsed or certified by TMDB.
