"""LLM 호출을 한 곳에 모은다.

- 채팅: DeepInfra(유료, 기본) → Groq(무료) → Gemini(무료) 순서로 부르고,
  실패하거나 한도에 걸리면 다음 모델로 넘어간다. 키가 없는 제공자는 건너뛴다.
  세 곳 모두 OpenAI 방식 API(chat.completions)를 지원해서, 주소와 키만 바꿔
  같은 코드로 부른다. tool 호출(function calling) 형식도 같아서 Day 5 Agent에서도 그대로 쓴다.
- 임베딩: 한 모델만 쓴다. DeepInfra 키가 있으면 Qwen3-Embedding-8B, 없으면 Gemini 임베딩.
  임베딩은 색인과 검색에 같은 모델을 써야 하므로 실패해도 다른 모델로 넘어가지 않는다.
- 모든 호출은 logs/llm_calls.jsonl에 한 줄씩 남긴다(제공자, 모델, 성공 여부, 걸린 시간).
- LLM_CACHE=1이면 같은 요청에 저장해 둔 응답을 다시 쓴다(개발 중 무료 한도 아끼기).

실행하면 연결 확인: .venv\\Scripts\\python llm.py
"""
import hashlib
import json
import os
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
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

# 2026-12-11 비교(근거 답변, 근거 없음, 여러 글 정리, 중복 판단 JSON, tool 선택):
# - DeepSeek-V4.1-Flash-1017: 출처 표시가 가장 정확하고 답이 간결했다 → 기본
# - DeepSeek-V4-Flash: 거의 비슷하고 가장 싸다 → DeepInfra 안의 예비
# - DeepSeek-V4.1-Flash: 질문과 관계없는 글까지 끌어와 답이 어색한 경우가 있었다
# - Qwen3.8-Flash: 느리고(2~7초) 답에 중국어 글자가 섞였다
# 둘 다 실패하면 다른 회사 모델인 Groq gpt-oss로 넘어간다.
DEFAULT_DEEPINFRA_MODELS = ["deepseek-ai/DeepSeek-V4.1-Flash-1017", "deepseek-ai/DeepSeek-V4-Flash"]
# 2026-12-11 비교: gpt-oss-120b가 한국어 답변·출처 표시·tool 호출 모두 안정적이었다.
# qwen3.8-27b는 tool 호출에서 400 오류가 나서 넣지 않았다.
DEFAULT_GROQ_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
# Gemini 무료 등급은 모델마다 하루 한도가 따로 있어서, 예비 모델을 여러 개 둔다.
DEFAULT_GEMINI_MODELS = ["gemini-3.5-flash", "gemini-3.7-flash", "gemini-3.5-flash-lite"]
DEFAULT_EMBEDDING_MODELS = {"deepinfra": "Qwen/Qwen3-Embedding-8B", "gemini": "gemini-embedding-001"}
# Qwen3 임베딩은 "질문" 쪽에만 할 일을 적은 지시문을 붙이면 검색이 더 정확해진다(문서 쪽에는 붙이지 않는다).
QUERY_INSTRUCTION = "Given a question about movies, retrieve relevant posts from a Korean movie discussion board"

REQUEST_TIMEOUT = 30          # 초
RATE_LIMIT_COOLDOWN = 300     # 429를 받은 모델은 5분 동안 건너뛴다
EMBED_BATCH_SIZE = 50         # 임베딩 요청 한 번에 보낼 문장 수


class LLMError(Exception):
    """모든 제공자가 실패했을 때. attempts에 제공자별 실패 이유가 들어 있다.
    Agent는 이 내용을 최종 답변의 '실패 이유'로 쓸 수 있다."""

    def __init__(self, message, attempts=None):
        super().__init__(message)
        self.attempts = attempts or []


@dataclass
class Provider:
    name: str      # "deepinfra", "groq", "gemini"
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
    attempts: list = field(default_factory=list)   # 성공 전에 실패한 제공자들
    cached: bool = False

    @property
    def text(self):
        return self.message.get("content") or ""

    @property
    def tool_calls(self):
        return self.message.get("tool_calls") or []


# ---------- 제공자 목록 ----------

_clients = {}
_cooldown_until = {}   # label -> 이 시각까지 건너뜀


def _client(provider):
    key = (provider.base_url, provider.api_key)
    if key not in _clients:
        # SDK의 자동 재시도는 끈다. 실패하면 다음 제공자로 넘어가는 게 더 빠르고 한도도 아낀다.
        _clients[key] = OpenAI(api_key=provider.api_key, base_url=provider.base_url,
                               timeout=REQUEST_TIMEOUT, max_retries=0)
    return _clients[key]


def available_providers():
    """시도할 순서대로 제공자 목록을 돌려준다. 키가 없는 제공자는 빠진다."""
    def models(env_name, defaults):
        # .env에 모델을 적으면 그 모델을 맨 앞에 두고, 나머지 기본 모델을 뒤에 붙인다.
        first = os.getenv(env_name, "").strip()
        return ([first] if first else []) + [m for m in defaults if m != first]

    providers = []
    deepinfra_key = os.getenv("DEEPINFRA_API_KEY", "").strip()
    if deepinfra_key:
        providers += [Provider("deepinfra", m, DEEPINFRA_BASE_URL, deepinfra_key)
                      for m in models("DEEPINFRA_MODEL", DEFAULT_DEEPINFRA_MODELS)]

    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if groq_key:
        providers += [Provider("groq", m, GROQ_BASE_URL, groq_key)
                      for m in models("GROQ_MODEL", DEFAULT_GROQ_MODELS)]

    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key:
        providers += [Provider("gemini", m, GEMINI_BASE_URL, gemini_key)
                      for m in models("GEMINI_MODEL", DEFAULT_GEMINI_MODELS)]
    return providers


# ---------- 로그와 캐시 ----------

def _log(entry):
    LOG_DIR.mkdir(exist_ok=True)
    entry = {"time": datetime.now().isoformat(timespec="seconds"), **entry}
    with CALL_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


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
    """메시지를 보내고 첫 번째로 성공한 제공자의 답을 돌려준다.

    messages: [{"role": "system"|"user"|"assistant"|"tool", "content": ...}, ...]
    tools: OpenAI 형식 tool 정의 목록 (Day 5 Agent에서 사용)
    json_mode: True면 JSON 객체로만 답하게 한다
    providers: 시도할 제공자 목록 (기본은 available_providers())
    """
    providers = providers if providers is not None else available_providers()
    if not providers:
        raise LLMError("사용할 수 있는 LLM이 없습니다. .env에 DEEPINFRA_API_KEY, GROQ_API_KEY, "
                       "GEMINI_API_KEY 중 하나를 넣어 주세요.")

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

    attempts = []
    for p in providers:
        if _cooldown_until.get(p.label, 0) > time.time():
            attempts.append({"provider": p.label, "error": "최근 호출 한도 초과로 건너뜀"})
            continue

        started = time.time()
        try:
            resp = _client(p).chat.completions.create(model=p.model, **params)
        except (openai.RateLimitError, openai.APITimeoutError, openai.APIConnectionError,
                openai.APIStatusError) as err:
            reason = _short_error(err)
            if isinstance(err, openai.RateLimitError):
                _cooldown_until[p.label] = time.time() + RATE_LIMIT_COOLDOWN
            attempts.append({"provider": p.label, "error": reason})
            _log({"kind": "chat", "provider": p.name, "model": p.model, "ok": False, "error": reason,
                  "detail": str(err)[:300], "latency_ms": int((time.time() - started) * 1000)})
            continue

        message = _message_to_dict(resp.choices[0].message)
        usage = resp.usage.model_dump() if resp.usage else None
        _log({"kind": "chat", "provider": p.name, "model": p.model, "ok": True,
              "latency_ms": int((time.time() - started) * 1000),
              "tokens": usage and usage.get("total_tokens"), "fallback_from": [a["provider"] for a in attempts]})
        if cache_file:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps({"message": message, "provider": p.name, "model": p.model},
                                             ensure_ascii=False), encoding="utf-8")
        return ChatResult(message, p.name, p.model, attempts)

    summary = ", ".join(f"{a['provider']}: {a['error']}" for a in attempts)
    raise LLMError(f"모든 LLM 호출이 실패했습니다 ({summary})", attempts)


def ask(prompt, system=None, **kwargs):
    """질문 하나를 보내고 답 텍스트만 받는 간단한 버전."""
    messages = [{"role": "system", "content": system}] if system else []
    messages.append({"role": "user", "content": prompt})
    return chat(messages, **kwargs).text


# ---------- 임베딩 ----------

def embedding_provider():
    """임베딩에 쓸 제공자. EMBEDDING_PROVIDER로 고를 수 있고, 비우면 DeepInfra 키가 있으면 DeepInfra."""
    name = os.getenv("EMBEDDING_PROVIDER", "").strip().lower()
    if not name:
        name = "deepinfra" if os.getenv("DEEPINFRA_API_KEY", "").strip() else "gemini"
    if name not in DEFAULT_EMBEDDING_MODELS:
        raise LLMError(f"EMBEDDING_PROVIDER는 deepinfra나 gemini여야 합니다 (지금 값: {name})")
    key_name = "DEEPINFRA_API_KEY" if name == "deepinfra" else "GEMINI_API_KEY"
    key = os.getenv(key_name, "").strip()
    if not key:
        raise LLMError(f"임베딩에 쓸 {key_name}가 없습니다.")
    model = os.getenv("EMBEDDING_MODEL", "").strip() or DEFAULT_EMBEDDING_MODELS[name]
    base_url = DEEPINFRA_BASE_URL if name == "deepinfra" else GEMINI_BASE_URL
    return Provider(name, model, base_url, key)


def embedding_model():
    """색인에 기록하는 임베딩 모델 이름. 키가 없어도 이름은 알 수 있게 한다."""
    try:
        return embedding_provider().model
    except LLMError:
        return os.getenv("EMBEDDING_MODEL", "").strip() or "(설정 없음)"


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
        # Gemini는 index 값을 비워서 돌려주는 경우가 있어서, 보낸 순서 그대로 받는다고 보고 쓴다.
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
