"""RAG 질의응답 API.

POST /api/rag/ask   {"question": "...", "movie_id": 27205(선택)}
  → {"answer", "insufficient", "sources": [{number, post_id, title, score, cited, ...}], "model", ...}

오류
  400 validation_error  질문이 비었거나 너무 김, movie_id 형식이 틀림
  503 index_not_ready   색인이 비었거나 임베딩 모델이 바뀌어 다시 색인해야 함
  503 llm_unavailable   임베딩이나 LLM 호출이 모두 실패함 (제공자별 실패 이유를 메시지에 담는다)
"""
from flask import Blueprint, jsonify, request

import llm
from api.errors import ApiError
from rag import answer as rag_answer
from rag.index import RagIndexError

bp = Blueprint("rag", __name__, url_prefix="/api/rag")

QUESTION_MAX = 300


@bp.post("/ask")
def ask():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(400, "invalid_json", "요청 본문은 JSON 객체여야 합니다.")

    question = data.get("question")
    if not isinstance(question, str) or not question.strip():
        raise ApiError(400, "validation_error", "질문을 입력하세요.")
    question = " ".join(question.split())
    if len(question) > QUESTION_MAX:
        raise ApiError(400, "validation_error", f"질문은 {QUESTION_MAX}자 이하로 입력하세요.")

    movie_id = data.get("movie_id")
    if movie_id is not None and (isinstance(movie_id, bool) or not isinstance(movie_id, int) or movie_id <= 0):
        raise ApiError(400, "validation_error", "movie_id는 양의 정수여야 합니다.")

    try:
        return jsonify(rag_answer.answer(question, movie_id))
    except RagIndexError as err:
        raise ApiError(503, "index_not_ready", str(err))
    except llm.LLMError as err:
        raise ApiError(503, "llm_unavailable", f"AI 답변을 만들지 못했습니다. {err}")
