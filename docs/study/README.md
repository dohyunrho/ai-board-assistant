# 학습 문서 목차

Day마다 공부할 개념을 정리한 문서입니다. 각 문서는 **개념 설명 → 우리 코드에서는 → 스스로 점검 질문** 순서로 되어 있습니다.
직접 실행해 보는 노트북(`notebooks/`)과 짝을 이룹니다. 문서로 이유를 이해하고, 노트북으로 동작을 확인하세요.

| Day | 학습 문서 | 실행 노트북 | 상태 |
| --- | --- | --- | --- |
| 1 | [웹 게시판의 뼈대](day1_web_board.md): HTTP, Flask, fetch·XSS, MongoDB, 검증, 외부 API, seed | [day1_board.ipynb](../../notebooks/day1_board.ipynb) | 구현 완료 |
| 2 | [LLM API와 RAG의 재료](day2_llm_rag_basics.md): 메시지·토큰, 장애 대응(LLMError, fallback 트레이드오프), function calling, 임베딩, chunk, 벡터 DB·프로세스 간 동기화, 색인 갱신(백그라운드 큐), 검색 평가 | [day2_llm_rag.ipynb](../../notebooks/day2_llm_rag.ipynb) | 구현 완료 |
| 3 | [근거를 대며 답하는 RAG](day3_rag_answer.md): 답변 파이프라인, 기준선 측정, grounding, 출처 검증, 근거 부족 두 갈래, 프롬프트 인젝션 실험 | [day3_rag_answer.ipynb](../../notebooks/day3_rag_answer.ipynb) | 구현 완료 |
| 4 | [MCP 서버와 tool 설계](day4_mcp.md): MCP 구조, JSON-RPC·stdio, `MCPServer`(SDK v2), tool 설계, 검증 두 겹·오류 형식, middleware 로그, 중복 기준 측정, pytest·가짜 | [day4_mcp.ipynb](../../notebooks/day4_mcp.ipynb) | 구현 완료 |
| 5 | [Agent와 통합 시나리오](day5_agent.md): 워크플로 vs Agent, 루프와 병렬 tool 호출, 유형별 tool, 최대 반복·중복 차단, 실패 처리, 동기 Flask ↔ 비동기 MCP, 실행 로그, 안전, 테스트 질문 평가 | [day5_agent.ipynb](../../notebooks/day5_agent.ipynb) | 구현 완료 |

**예습** 문서는 구현 전에 개념을 먼저 익히려고 쓴 것입니다. 그날 구현이 끝나면 실제 코드 위치와 측정 결과로 내용을 고치고 노트북을 추가합니다.

## 공부하는 방법 제안
1. 그날 작업 전에 학습 문서를 한 번 읽는다(예습).
2. 작업 후 노트북을 위에서부터 실행하며 문서의 설명이 실제로 그런지 확인한다.
3. 문서 끝의 "스스로 설명해 보기"를 말이나 글로 답해 본다. 막히는 부분이 다시 볼 곳이다.
4. 노트북의 연습 문제를 푼다.
