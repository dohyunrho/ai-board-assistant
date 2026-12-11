"""Agent API.

POST /api/agent/run
  {"request": "...",                                   필수, 1~500자
   "draft": {"title": "...", "body": "..."},           선택: 글쓰기 화면의 "AI로 점검"이 작성 중인 글을 함께 보낸다
   "post_id": "..."}                                   선택: 상세 화면의 "AI 요약"이 보고 있는 글 ID를 보낸다
  → {"status": "ok"|"failed", "type", "type_label", "answer", "final_answer", "used_tools", "failures",
     "steps", "artifacts", "stopped_reason", "llm_calls", "latency_ms", ...}

LLM이 도중에 모두 실패해도 200으로 돌려준다(status: "failed"). 그때까지 실행한 tool 기록과 실패 이유를
화면에 보여 주려는 것이다. Agent를 시작조차 못 한 경우만 오류다.

오류
  400 invalid_json / validation_error
  503 mcp_unavailable   MCP 서버 프로세스를 띄우지 못함
"""
from flask import Blueprint, jsonify, request

from agent import runner
from api.errors import ApiError
from db import parse_object_id

bp = Blueprint("agent", __name__, url_prefix="/api/agent")

REQUEST_MAX = 500
DRAFT_TITLE_MAX = 100
DRAFT_BODY_MAX = 5000


def _text(value, label, max_len, required):
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise ApiError(400, "validation_error", f"{label}은(는) 문자열이어야 합니다.")
    value = value.strip()
    if required and not value:
        raise ApiError(400, "validation_error", f"{label}을(를) 입력하세요.")
    if len(value) > max_len:
        raise ApiError(400, "validation_error", f"{label}은(는) {max_len}자 이하로 입력하세요.")
    return value


@bp.post("/run")
def run():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(400, "invalid_json", "요청 본문은 JSON 객체여야 합니다.")

    text = _text(data.get("request"), "요청", REQUEST_MAX, required=True)

    draft = data.get("draft")
    if draft is not None:
        if not isinstance(draft, dict):
            raise ApiError(400, "validation_error", "draft는 {title, body} 객체여야 합니다.")
        draft = {"title": _text(draft.get("title"), "draft.title", DRAFT_TITLE_MAX, required=False),
                 "body": _text(draft.get("body"), "draft.body", DRAFT_BODY_MAX, required=False)}
        if not draft["title"] and not draft["body"]:
            raise ApiError(400, "validation_error", "점검할 제목이나 본문을 입력하세요.")

    post_id = data.get("post_id")
    if post_id is not None and (not isinstance(post_id, str) or parse_object_id(post_id) is None):
        raise ApiError(400, "validation_error", "post_id 형식이 틀렸습니다.")

    try:
        return jsonify(runner.run(text, draft=draft, post_id=post_id))
    except runner.AgentError as err:
        raise ApiError(503, "mcp_unavailable", f"AI 도구 서버를 시작하지 못했습니다. {err}")
