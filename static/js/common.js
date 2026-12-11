// 모든 화면이 같이 쓰는 함수: API 호출, HTML 이스케이프, 날짜 표시, 머리글/바닥글.

/** API를 호출하고 JSON을 돌려준다. 실패하면 서버가 보낸 오류 메시지로 Error를 던진다. */
async function api(path, options = {}) {
  const opts = { ...options, headers: { ...(options.headers || {}) } };
  if (opts.body && typeof opts.body !== "string") {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.body);
  }
  let res;
  try {
    res = await fetch(path, opts);
  } catch {
    throw new Error("서버에 연결하지 못했습니다.");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const err = new Error(data?.error?.message || `요청이 실패했습니다 (HTTP ${res.status}).`);
    err.code = data?.error?.code;
    throw err;
  }
  return data;
}

/** 사용자가 쓴 글을 innerHTML에 넣기 전에 반드시 거친다 (스크립트 삽입 방지). */
function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

/** "2026-12-11T15:18:09" → "2026.12.11 15:18" */
function formatDate(iso) {
  if (!iso) return "";
  const [d, t = ""] = iso.split("T");
  return `${d.replaceAll("-", ".")} ${t.slice(0, 5)}`.trim();
}

function tagChips(tags) {
  return (tags || [])
    .map((t) => `<a class="tag" href="/?tag=${encodeURIComponent(t)}">#${escapeHtml(t)}</a>`)
    .join("");
}

function movieBadge(movie) {
  if (!movie) return "";
  return `<a class="movie-badge" href="/movies/${movie.tmdb_id}">🎬 ${escapeHtml(movie.title)}</a>`;
}

function showMessage(el, text, kind = "error") {
  el.innerHTML = `<p class="message ${kind}">${escapeHtml(text)}</p>`;
}

function renderLayout(active) {
  const nav = [
    ["/", "게시판", "board"],
    ["/movies", "영화 탐색", "movies"],
    ["/write", "글쓰기", "write"],
    ["/assistant", "AI 도우미", "assistant"],
  ]
    .map(([href, label, key]) => `<a href="${href}" class="${key === active ? "active" : ""}">${label}</a>`)
    .join("");

  document.getElementById("site-header").innerHTML = `
    <div class="header-inner">
      <a class="logo" href="/">영화 게시판 <span>AI 게시판 도우미</span></a>
      <nav>${nav}</nav>
    </div>`;

  // TMDB 이용 조건에 따른 출처 표기
  document.getElementById("site-footer").innerHTML = `
    <p>영화 정보 출처: <a href="https://www.themoviedb.org/" target="_blank" rel="noopener">TMDB</a>.
    This product uses the TMDB API but is not endorsed or certified by TMDB.</p>`;
}

// ---------- Agent 결과 표시 (Day 5: AI 도우미, 글쓰기 "AI로 점검", 상세 "AI 요약"이 같이 쓴다) ----------

/** LLM 답에 자주 나오는 마크다운 몇 가지만 HTML로 바꾼다: **굵게**, "- " 목록, "# " 제목, | 표 |.
 *  먼저 escapeHtml로 전체를 안전하게 만든 다음 바꾸므로, 답이나 게시글 속 HTML·스크립트는 글자로만 보인다. */
function renderMarkdownLite(text) {
  const inline = (s) => s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>");
  const lines = escapeHtml(text || "").split("\n");
  const out = [];
  let list = null;
  let table = null;
  const flush = () => {
    if (list) { out.push(`<ul>${list.join("")}</ul>`); list = null; }
    if (table) {
      const rows = table.filter((cells) => !cells.every((c) => /^:?-{2,}:?$/.test(c)));   // |---|---| 줄은 뺀다
      const [head, ...body] = rows;
      out.push(`<table class="md-table"><thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead>`
        + `<tbody>${body.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
      table = null;
    }
  };
  for (const raw of lines) {
    const line = raw.trim();
    if (/^\|.*\|$/.test(line)) {
      if (list) flush();
      (table ||= []).push(line.slice(1, -1).split("|").map((c) => c.trim()));
      continue;
    }
    if (/^[-*] /.test(line)) {
      if (table) flush();
      (list ||= []).push(`<li>${inline(line.slice(2))}</li>`);
      continue;
    }
    flush();
    if (!line) continue;
    const heading = line.match(/^#{1,4} (.+)/);
    out.push(heading ? `<h3 class="md-heading">${inline(heading[1])}</h3>` : `<p>${inline(line)}</p>`);
  }
  flush();
  return out.join("");
}

const AGENT_STATUS_TEXT = {
  ok: "성공", error: "실패", blocked_duplicate: "중복 호출이라 실행 안 함", rejected: "거부", skipped: "한도 초과로 건너뜀",
};

/** Agent 결과의 공통 부분: 요청 유형, 사용한 tool, 실패 이유, 실행 단계(접기), 걸린 시간. */
function agentDetailsHtml(r) {
  const tools = r.used_tools.length
    ? r.used_tools.map((t) => `<span class="tool-chip ${t.ok ? "" : "failed"}">${escapeHtml(t.name)}${t.calls > 1 ? ` ×${t.calls}` : ""}</span>`).join("")
    : `<span class="muted">없음</span>`;
  const failures = r.failures.length
    ? `<div class="message error agent-failures"><strong>확인하지 못한 것</strong><ul>${r.failures
        .map((f) => `<li>${escapeHtml(f.tool || "Agent")}: ${escapeHtml(f.message)}</li>`).join("")}</ul></div>`
    : "";
  const steps = r.steps.map((s) => {
    const args = s.arguments ? escapeHtml(JSON.stringify(s.arguments)) : "";
    const detail = s.error ? ` — ${escapeHtml(s.error.code)}: ${escapeHtml(s.error.message)}`
      : s.result ? ` — ${escapeHtml(JSON.stringify(s.result))}` : "";
    return `<li><span class="step-no">${s.step}</span> <code>${escapeHtml(s.tool)}</code>
      <span class="step-status ${escapeHtml(s.status)}">${AGENT_STATUS_TEXT[s.status] || escapeHtml(s.status)}</span>
      ${s.latency_ms != null ? `<span class="muted">${s.latency_ms}ms</span>` : ""}
      <div class="step-args">${args}${detail}</div></li>`;
  }).join("");
  const stopped = { answered: "답변 완료", max_steps: "반복 한도 도달", llm_error: "LLM 실패" }[r.stopped_reason] || r.stopped_reason;
  return `${failures}
    <div class="agent-tools"><span class="muted">사용한 tool</span> ${tools}</div>
    <details class="agent-steps"><summary>실행 과정 보기 (tool 호출 ${r.steps.length}번, LLM 호출 ${r.llm_calls}번)</summary>
      <p class="muted">요청 유형: <strong>${escapeHtml(r.type_label)}</strong> — ${escapeHtml(r.classification_reason)}</p>
      <ol class="step-list">${steps || "<li class='muted'>tool 호출 없음</li>"}</ol>
      <p class="muted">종료: ${escapeHtml(stopped)} · 모델 ${escapeHtml(r.models.join(", "))} · 실행 ID ${escapeHtml(r.run_id)}</p>
    </details>
    <p class="muted answer-meta">${(r.latency_ms / 1000).toFixed(1)}초</p>`;
}

/** 요청 유형 배지 */
function agentTypeBadge(r) {
  return `<span class="type-badge">${escapeHtml(r.type_label)}</span>`;
}
