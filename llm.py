"""LLM 호출을 한 곳에 모은다 (DeepInfra 단일 제공자).

- 채팅: deepseek-ai/DeepSeek-V4.1-Flash-1017 (DEEPINFRA_MODEL로 변경 가능)
- 임베딩: Qwen/Qwen3-Embedding-8B (EMBEDDING_MODEL로 변경 가능)
- 모든 호출은 logs/llm_calls.jsonl에 한 줄씩 남긴다(제공자, 모델, 성공 여부, 걸린 시간).
- LLM_CACHE=1이면 같은 요청에 저장해 둔 응답을 다시 쓴다(개발용).

실행하면 연결 확인: .venv\\Scripts\\python llm.py
"""
import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import openai
from openai import OpenAI

ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "logs"
CALL_LOG = LOG_DIR / "llm_calls.jsonl"
CACHE_DIR = LOG_DIR / "llm_cache"

DEEPINFRA_BASE_URL = "https://api.deepinfra.com/v1/openai"
DEFAULT_CHAT_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash-1017"
DEFAULT_EMBEDDING_MODEL = "Qwen/Qwen3-Embedding-8B"

# Qwen3 임베딩은 "질문" 쪽에만 할 일을 적은 지시문을 붙이면 검색이 더 정확해진다(문서 쪽에는 붙이지 않는다).
QUERY_INSTRUCTION = "Given a question about movies, retrieve relevant posts from a Korean movie discussion board"

REQUEST_TIMEOUT = 30          # 초
EMBED_BATCH_SIZE = 50         # 임베딩 요청 한 번에 보낼 문장 수


class LLMError(Exception):
    """LLM 호출이 실패했을 때. attempts에 실패 이유가 들어 있다."""

    def __init__(self, message, attempts=None):
        super().__init__(message)
        self.attempts = attempts or []


@dataclass
class Provider:
    name: str      # "deepinfra"
    model: str
    base_url: str
    api_key: str

    @property
    def label(self):
        return f"{self.name}/{self.model}"


@dataclass
class ChatResult:
    message: dict              # {"role": "assistant", "content": ..., "tool_calls": [...]}
    provider: str
    model: str
    attempts: list = field(default_factory=list)
    cached: bool = False

    @property
    def text(self):
        return self.message.get("content") or ""

    @property
    def tool_calls(self):
        return self.message.get("tool_calls") or []


# ---------- 제공자 ----------

_clients = {}
_state_lock = threading.Lock()
_log_lock = threading.Lock()


def _client(provider):
    key = (provider.base_url, provider.api_key)
    with _state_lock:
        if key not in _clients:
            _clients[key] = OpenAI(api_key=provider.api_key, base_url=provider.base_url,
                                   timeout=REQUEST_TIMEOUT, max_retries=0)
        return _clients[key]


def available_providers():
    """채팅에 사용할 DeepInfra 단일 제공자를 돌려준다. 키가 없으면 빈 목록."""
    key = os.getenv("DEEPINFRA_API_KEY", "").strip()
    if not key:
        return []
    model = os.getenv("DEEPINFRA_MODEL", "").strip() or DEFAULT_CHAT_MODEL
    return [Provider("deepinfra", model, DEEPINFRA_BASE_URL, key)]


# ---------- 로그와 캐시 ----------

def _log(entry):
    LOG_DIR.mkdir(exist_ok=True)
    entry = {"time": datetime.now().isoformat(timespec="seconds"), **entry}
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with _log_lock:
        with CALL_LOG.open("a", encoding="utf-8") as f:
            f.write(line)


def _cache_path(payload):
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return CACHE_DIR / f"{digest[:32]}.json"


def _cache_enabled():
    return os.getenv("LLM_CACHE", "").strip() in ("1", "true", "yes")


def _message_to_dict(msg):
    """SDK 응답 객체를 제공자와 상관없는 dict로 바꾼다(저장·로그·Agent 대화 기록에 그대로 쓸 수 있다)."""
    data = {"role": "assistant", "content": msg.content}
    if msg.tool_calls:
        data["tool_calls"] = [
            {"id": tc.id, "type": "function",
             "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
            for tc in msg.tool_calls
        ]
    return data


def _short_error(err):
    if isinstance(err, openai.RateLimitError):
        return "호출 한도 초과(429)"
    if isinstance(err, openai.APITimeoutError):
        return "응답 시간 초과"
    if isinstance(err, openai.APIConnectionError):
        return "연결 실패"
    if isinstance(err, openai.APIStatusError):
        return f"HTTP {err.status_code} 오류"
    return type(err).__name__


# ---------- 채팅 ----------

def chat(messages, tools=None, tool_choice=None, temperature=0.3, json_mode=False,
         max_tokens=None, providers=None):
    """메시지를 보내고 DeepInfra 채팅 모델의 답을 돌려준다.

    messages: [{"role": "system"|"user"|"assistant"|"tool", "content": ...}, ...]
    tools: OpenAI 형식 tool 정의 목록 (Agent에서 사용)
    json_mode: True면 JSON 객체로만 답하게 한다
    providers: 사용할 제공자 목록 (기본은 available_providers())
    """
    providers = providers if providers is not None else available_providers()
    if not providers:
        raise LLMError("사용할 수 있는 LLM이 없습니다. .env에 DEEPINFRA_API_KEY를 넣어 주세요.")

    params = {"messages": messages, "temperature": temperature}
    if tools:
        params["tools"] = tools
        if tool_choice:
            params["tool_choice"] = tool_choice
    if json_mode:
        params["response_format"] = {"type": "json_object"}
    if max_tokens:
        params["max_tokens"] = max_tokens

    cache_file = None
    if _cache_enabled():
        cache_file = _cache_path(params)
        if cache_file.exists():
            saved = json.loads(cache_file.read_text(encoding="utf-8"))
            _log({"kind": "chat", "provider": saved["provider"], "model": saved["model"], "ok": True, "cached": True})
            return ChatResult(saved["message"], saved["provider"], saved["model"], cached=True)

    p = providers[0]
    started = time.time()
    try:
        resp = _client(p).chat.completions.create(model=p.model, **params)
    except (openai.RateLimitError, openai.APITimeoutError, openai.APIConnectionError,
            openai.APIStatusError) as err:
        reason = _short_error(err)
        attempt = {"provider": p.label, "error": reason}
        _log({"kind": "chat", "provider": p.name, "model": p.model, "ok": False, "error": reason,
              "detail": str(err)[:300], "latency_ms": int((time.time() - started) * 1000)})
        raise LLMError(f"LLM 호출이 실패했습니다 ({p.label}: {reason})", [attempt])

    message = _message_to_dict(resp.choices[0].message)
    usage = resp.usage.model_dump() if resp.usage else None
    _log({"kind": "chat", "provider": p.name, "model": p.model, "ok": True,
          "latency_ms": int((time.time() - started) * 1000),
          "tokens": usage and usage.get("total_tokens"), "fallback_from": []})
    if cache_file:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps({"message": message, "provider": p.name, "model": p.model},
                                         ensure_ascii=False), encoding="utf-8")
    return ChatResult(message, p.name, p.model)


def ask(prompt, system=None, **kwargs):
    """질문 하나를 보내고 답 텍스트만 받는 간단한 버전."""
    messages = [{"role": "system", "content": system}] if system else []
    messages.append({"role": "user", "content": prompt})
    return chat(messages, **kwargs).text


# ---------- 임베딩 ----------

def embedding_provider():
    """임베딩에 쓸 DeepInfra 제공자."""
    key = os.getenv("DEEPINFRA_API_KEY", "").strip()
    if not key:
        raise LLMError("임베딩에 쓸 DEEPINFRA_API_KEY가 없습니다.")
    model = os.getenv("EMBEDDING_MODEL", "").strip() or DEFAULT_EMBEDDING_MODEL
    return Provider("deepinfra", model, DEEPINFRA_BASE_URL, key)


def embedding_model():
    """색인에 기록하는 임베딩 모델 이름. 키가 없어도 이름은 알 수 있게 한다."""
    return os.getenv("EMBEDDING_MODEL", "").strip() or DEFAULT_EMBEDDING_MODEL


def _prepare(texts, kind, model):
    if kind == "query" and "qwen3-embedding" in model.lower():
        return [f"Instruct: {QUERY_INSTRUCTION}\nQuery: {t}" for t in texts]
    return list(texts)


def embed(texts, kind="document", retries=3):
    """문장 목록을 벡터 목록으로 바꾼다. 여러 문장을 한 요청에 묶어 보내서 호출 수를 줄인다.

    kind: "document"(색인할 게시글 chunk) 또는 "query"(검색 질문).
    """
    provider = embedding_provider()
    texts = _prepare(texts, kind, provider.model)

    vectors = []
    for start in range(0, len(texts), EMBED_BATCH_SIZE):
        batch = texts[start:start + EMBED_BATCH_SIZE]
        for attempt in range(retries):
            started = time.time()
            try:
                resp = _client(provider).embeddings.create(model=provider.model, input=batch,
                                                           encoding_format="float")
                break
            except (openai.RateLimitError, openai.APITimeoutError, openai.APIConnectionError,
                    openai.InternalServerError) as err:
                reason = _short_error(err)
                _log({"kind": "embed", "provider": provider.name, "model": provider.model, "ok": False,
                      "error": reason, "count": len(batch), "detail": str(err)[:300]})
                if attempt == retries - 1:
                    raise LLMError(f"임베딩 실패: {reason}", [{"provider": provider.label, "error": reason}])
                time.sleep(5 * (attempt + 1))
            except openai.APIStatusError as err:
                reason = _short_error(err)
                _log({"kind": "embed", "provider": provider.name, "model": provider.model, "ok": False,
                      "error": reason, "count": len(batch), "detail": str(err)[:300]})
                raise LLMError(f"임베딩 실패: {reason}", [{"provider": provider.label, "error": reason}])
        if len(resp.data) != len(batch):
            raise LLMError(f"임베딩 개수가 맞지 않습니다 (보냄 {len(batch)}, 받음 {len(resp.data)})")
        vectors += [d.embedding for d in resp.data]
        _log({"kind": "embed", "provider": provider.name, "model": provider.model, "ok": True,
              "count": len(batch), "latency_ms": int((time.time() - started) * 1000)})
    return vectors


# ---------- 연결 확인 ----------

if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    question = "영화 인셉션의 마지막 장면에 대해 해석이 갈리는 이유를 세 문장으로 설명해 줘."
    print(f"질문: {question}\n")
    for p in available_providers():
        try:
            r = chat([{"role": "user", "content": question}], providers=[p], max_tokens=400)
            print(f"[{p.label}]\n{r.text.strip()}\n")
        except LLMError as err:
            print(f"[{p.label}] 실패: {err}\n")
    print(f"임베딩: {embedding_provider().label}, {len(embed(['연결 확인'])[0])}차원")
