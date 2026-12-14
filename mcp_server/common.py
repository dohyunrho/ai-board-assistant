"""모든 tool이 같이 쓰는 것: 오류 형식, 오류 변환, 호출 로그.

오류는 두 곳에서 생긴다.
  1. 입력 모양이 스키마와 다를 때(문자열 자리에 숫자, 범위 밖 숫자, 없는 tool 이름)
     → MCP SDK가 tool 함수를 부르기 전에 막는다. 메시지가 pydantic 영어 문장이다.
  2. tool 안에서 실패할 때(없는 게시글, TMDB 실패, LLM 실패)
     → 우리 코드가 ToolFail을 던지고, @tool_errors가 오류 결과로 바꾼다.

두 경우 모두 결과는 Day 1 API와 같은 모양이다.
    {"error": {"code": "validation_error", "message": "..."}}   + MCP의 isError: true
LLM은 이 메시지를 읽고 인자를 고쳐 다시 부르거나, 사용자에게 실패 이유를 말한다.

호출 로그는 middleware(모든 요청이 지나가는 곳) 한 곳에서 남긴다. 그래야 1번처럼
tool 함수까지 오지 못한 호출도 빠짐없이 기록된다.
"""
import functools
import json
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from mcp_types import CallToolResult, TextContent

import llm
import tmdb
from rag.index import RagIndexError

ROOT = Path(__file__).resolve().parent.parent
TOOL_LOG = ROOT / "logs" / "mcp_tools.jsonl"
logger = logging.getLogger("mcp_server")
_log_lock = threading.Lock()


class ToolFail(Exception):
    """tool이 예상한 실패. code는 프로그램이 읽는 값, message는 LLM과 사람이 읽는 문장."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _text_result(data, is_error=False):
    # 줄바꿈·들여쓰기 없는 JSON. SDK 기본값(들여쓰기 2칸)보다 20~30% 짧다.
    # 이 결과는 Day 5 Agent가 LLM에게 그대로 넘기므로 작을수록 좋다.
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=is_error)


def error_result(code, message):
    return _text_result({"error": {"code": code, "message": message}}, is_error=True)


def tool_errors(fn):
    """tool 함수의 결과를 작은 JSON으로, 함수 안에서 난 오류를 정해진 오류 결과로 바꾼다.

    functools.wraps가 원래 함수의 이름, 설명(docstring), 매개변수 정보를 그대로 옮겨 주므로
    MCP SDK는 이 껍데기를 보고도 원래 함수와 같은 입력 스키마를 만든다.
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return _text_result(fn(*args, **kwargs))
        except ToolFail as err:
            return error_result(err.code, err.message)
        except tmdb.TMDBError as err:  # 키 오류, 한도 초과, 시간 초과 등. 메시지에 키는 들어 있지 않다
            return error_result(err.code, err.message)
        except llm.LLMError as err:  # 모든 제공자가 실패. 제공자별 이유가 메시지에 들어 있다
            return error_result("llm_unavailable", f"LLM 호출이 모두 실패했습니다. {err}")
        except RagIndexError as err:
            return error_result("index_not_ready", str(err))
        except Exception:  # noqa: BLE001  예상하지 못한 오류: 자세한 내용은 서버 로그(stderr)에만 남긴다
            logger.exception("tool %s 실행 중 예상하지 못한 오류", fn.__name__)
            return error_result("internal_error", f"{fn.__name__} 실행 중 서버 내부 오류가 발생했습니다.")
    return wrapper


# ---------- 입력값 정리 ----------

def clean_text(value, label, max_len, required=True):
    """문자열 앞뒤 공백을 지우고 길이를 확인한다. 타입은 스키마가 이미 확인했다."""
    value = (value or "").strip()
    if not value:
        if required:
            raise ToolFail("validation_error", f"{label}이(가) 비어 있습니다.")
        return None
    if len(value) > max_len:
        raise ToolFail("validation_error", f"{label}은(는) {max_len}자 이하여야 합니다 (지금 {len(value)}자).")
    return value


def clean_tags(raw, limit):
    """LLM이 만든 태그 목록 정리: 문자열만, 앞의 #과 공백 제거, 20자 이하, 중복 제거."""
    tags = []
    for tag in raw if isinstance(raw, list) else []:
        if not isinstance(tag, str):
            continue
        tag = tag.strip().lstrip("#").strip()
        if tag and len(tag) <= 20 and tag not in tags:
            tags.append(tag)
    return tags[:limit]


def ask_json(messages, required_keys, max_tokens=800):
    """LLM에게 JSON 객체로 답하게 하고, 필요한 키가 있는지 확인한다."""
    reply = llm.chat(messages, json_mode=True, temperature=0.3, max_tokens=max_tokens)
    try:
        data = json.loads(reply.text)
    except json.JSONDecodeError:
        raise ToolFail("llm_bad_output", "LLM 응답이 JSON 형식이 아니었습니다. 다시 시도하세요.")
    if not isinstance(data, dict):
        raise ToolFail("llm_bad_output", "LLM 응답이 JSON 객체가 아니었습니다. 다시 시도하세요.")
    missing = [k for k in required_keys if k not in data]
    if missing:
        raise ToolFail("llm_bad_output", f"LLM 응답에 필요한 항목이 없습니다: {', '.join(missing)}")
    return data, reply


# ---------- 호출 로그 + 오류 모양 맞추기 (middleware) ----------

def _short(value, limit=200):
    """로그가 너무 커지지 않게 긴 문자열을 자른다."""
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f"…({len(value)}자)"
    if isinstance(value, dict):
        return {k: _short(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [_short(v, limit) for v in value[:10]]
    return value


def _sdk_error_to_ours(text):
    """MCP SDK가 만든 영어 오류(스키마 검증 실패, 없는 tool)를 우리 오류 모양으로 바꾼다."""
    if text.startswith("Unknown tool"):
        return "unknown_tool", f"없는 tool입니다: {text.split(':', 1)[-1].strip()}"
    if "validation error" in text:
        # "필드\n  설명 [type=...]" 쌍을 뽑아 "필드: 설명"으로 줄인다
        pairs = re.findall(r"\n(\w[\w.]*)\n\s+(.+?) \[type=", text)
        detail = "; ".join(f"{field}: {msg}" for field, msg in pairs) or text.splitlines()[0]
        return "validation_error", f"입력값이 스키마와 맞지 않습니다. {detail}"
    return "tool_error", text[:300]


def _summary(data):
    """결과를 통째로 남기지 않고, 목록은 개수만, 짧은 값은 그대로 남긴다."""
    if not isinstance(data, dict):
        return None
    out = {}
    for k, v in data.items():
        if isinstance(v, list):
            out[k] = f"{len(v)}개"
        elif isinstance(v, (int, float, bool)) or (isinstance(v, str) and len(v) <= 40):
            out[k] = v
    return out


def write_log(entry):
    TOOL_LOG.parent.mkdir(exist_ok=True)
    line = json.dumps({"time": datetime.now().isoformat(timespec="seconds"), **entry}, ensure_ascii=False) + "\n"
    with _log_lock:
        with TOOL_LOG.open("a", encoding="utf-8") as f:
            f.write(line)


async def log_tool_calls(ctx, call_next):
    """모든 MCP 요청이 지나가는 곳. tools/call만 골라 오류 모양을 맞추고 로그를 남긴다."""
    if ctx.method != "tools/call":
        return await call_next(ctx)

    params = ctx.params if isinstance(ctx.params, dict) else {}
    name, arguments = params.get("name"), params.get("arguments") or {}
    started = time.time()
    entry = {"tool": name, "input": _short(arguments)}
    try:
        result = await call_next(ctx)
    except Exception as err:  # 프로토콜 수준 오류. 기록만 하고 그대로 올려 보낸다
        write_log({**entry, "ok": False, "error": {"code": "protocol_error", "message": str(err)[:300]},
                   "latency_ms": int((time.time() - started) * 1000)})
        raise

    text = "".join(c.get("text", "") for c in result.get("content", []) if isinstance(c, dict)) if isinstance(result, dict) else ""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None

    if isinstance(result, dict) and result.get("isError"):
        if isinstance(data, dict) and "error" in data:
            error = data["error"]
        else:
            code, message = _sdk_error_to_ours(text)
            error = {"code": code, "message": message}
            result = {**result, "content": [{"type": "text", "text": json.dumps({"error": error}, ensure_ascii=False)}]}
        entry.update(ok=False, error=error)
    else:
        entry.update(ok=True, result=_summary(data))
    entry["latency_ms"] = int((time.time() - started) * 1000)
    write_log(entry)
    return result
