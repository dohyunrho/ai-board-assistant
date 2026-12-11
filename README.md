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
| `GEMINI_API_KEY` | Google AI Studio에서 발급한 Gemini API 키 |
| `GEMINI_MODEL` | 사용할 Gemini 모델 (비우면 `gemini-3.5-flash`) |

## 출처

영화 정보는 [TMDB](https://www.themoviedb.org/)에서 가져옵니다.
This product uses the TMDB API but is not endorsed or certified by TMDB.
