// 모든 화면이 같이 쓰는 함수: API 호출, HTML 이스케이프, 날짜 표시, 아이콘, 마스트헤드/바닥글.

const ICONS = {
  film: '<rect x="2" y="3" width="20" height="18" rx="2"/><path d="M7 3v18M17 3v18M2 9h5M2 15h5M17 9h5M17 15h5"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  "arrow-left": '<path d="M19 12H5M12 19l-7-7 7-7"/>',
  pen: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
  chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  compass: '<circle cx="12" cy="12" r="9"/><polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  star: '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
  moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
};

function icon(name, size = "") {
  const path = ICONS[name] || "";
  const extra = name === "star" ? " fill" : "";
  return `<svg class="icon ${size}${extra}" viewBox="0 0 24 24" aria-hidden="true">${path}</svg>`;
}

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
  } catch (err) {
    if (err?.name === "AbortError") throw err;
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
  return `<a class="movie-badge" href="/movies/${movie.tmdb_id}">${icon("film", "sm")} ${escapeHtml(movie.title)}</a>`;
}

function showMessage(el, text, kind = "error") {
  el.innerHTML = `<p class="message ${kind}">${escapeHtml(text)}</p>`;
}

/** 스피너와 진행 메시지를 표시한다. timer=true면 경과 초를 세고, onCancel이 있으면 취소 버튼을 붙인다.
 *  반환하는 stop() 함수를 finally에서 반드시 호출해 타이머를 정리한다. */
function renderLoading(el, text, { timer = false, onCancel = null } = {}) {
  const started = Date.now();
  el.innerHTML = `<div class="loading-box" role="status">
    <span class="spinner" aria-hidden="true"></span>
    <span>${escapeHtml(text)}${timer ? ` <span class="loading-elapsed num"></span>` : ""}</span>
    ${onCancel ? `<button type="button" class="btn loading-cancel">취소</button>` : ""}
  </div>`;
  if (onCancel) el.querySelector(".loading-cancel")?.addEventListener("click", onCancel);
  let intervalId = null;
  if (timer) {
    const elapsedEl = el.querySelector(".loading-elapsed");
    intervalId = setInterval(() => {
      const sec = Math.floor((Date.now() - started) / 1000);
      if (elapsedEl && sec > 0) elapsedEl.textContent = `(${sec}초)`;
    }, 1000);
  }
  return () => { if (intervalId) clearInterval(intervalId); };
}

/** 입력칸 아래에 글자 수 카운터를 붙인다. 프로그램에서 value를 바꾼 뒤에는 반환된 update()를 부른다. */
function bindCharCount(inputEl, maxLen) {
  const counter = document.createElement("div");
  counter.className = "char-count";
  inputEl.insertAdjacentElement("afterend", counter);
  const update = () => {
    const len = inputEl.value.length;
    counter.textContent = `${len.toLocaleString()} / ${maxLen.toLocaleString()}자`;
    counter.classList.toggle("near-limit", len >= Math.floor(maxLen * 0.9));
  };
  inputEl.addEventListener("input", update);
  update();
  return update;
}

function currentTheme() {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

function applyTheme(theme) {
  if (theme === "light") {
    document.documentElement.dataset.theme = "light";
  } else {
    delete document.documentElement.dataset.theme;
  }
  try { localStorage.setItem("theme", theme); } catch { /* 프라이빗 모드 등 무시 */ }
  const btn = document.getElementById("theme-toggle");
  if (btn) {
    const isLight = theme === "light";
    btn.innerHTML = icon(isLight ? "moon" : "sun");
    btn.title = isLight ? "다크 모드로 전환" : "화이트 모드로 전환";
    btn.setAttribute("aria-label", btn.title);
  }
}

function renderLayout(active) {
  const nav = [
    ["/", "게시판", "board"],
    ["/movies", "영화 탐색", "movies"],
    ["/assistant", "도우미", "assistant"],
  ]
    .map(([href, label, key]) => `<a href="${href}" class="${key === active ? "active" : ""}">${label}</a>`)
    .join("");

  document.getElementById("site-header").innerHTML = `
    <div class="header-inner">
      <a class="logo" href="/"><i class="mark" aria-hidden="true"></i>영화 게시판 <span>Q&amp;A · Review</span></a>
      <div class="header-nav-wrap">
        <nav aria-label="주 메뉴">${nav}</nav>
        <div class="header-actions">
          <button type="button" class="btn theme-btn" id="theme-toggle"></button>
          <a class="btn ${active === "write" ? "accent" : "primary"} header-write" href="/write">${icon("pen", "sm")} 글쓰기</a>
        </div>
      </div>
    </div>`;

  applyTheme(currentTheme());
  document.getElementById("theme-toggle").addEventListener("click", () => {
    applyTheme(currentTheme() === "light" ? "dark" : "light");
  });

  // TMDB 이용 조건에 따른 출처 표기
  document.getElementById("site-footer").innerHTML = `
    <p>영화 게시판 · Q&amp;A 및 관람 기록 아카이브</p>
    <p>영화 정보 출처: <a href="https://www.themoviedb.org/" target="_blank" rel="noopener">TMDB</a>.
    This product uses the TMDB API but is not endorsed or certified by TMDB.</p>`;
}

// ---------- Agent 결과 표시 (도우미, 글쓰기 점검, 게시글 토론 요약이 같이 쓴다) ----------

/** LLM 답에 자주 나오는 마크다운 몇 가지만 HTML로 바꾼다: **굵게**, "- "·"1. " 목록, "# " 제목, | 표 |.
 *  먼저 escapeHtml로 전체를 안전하게 만든 다음 바꾸므로, 답이나 게시글 속 HTML·스크립트는 글자로만 보인다. */
function renderMarkdownLite(text) {
  const inline = (s) => s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>");
  const lines = escapeHtml(text || "").split("\n");
  const out = [];
  let list = null;
  let listTag = null;
  let table = null;
  const flush = () => {
    if (list) { out.push(`<${listTag}>${list.join("")}</${listTag}>`); list = null; listTag = null; }
    if (table) {
      const rows = table.filter((cells) => !cells.every((c) => /^:?-{2,}:?$/.test(c)));   // |---|---| 줄은 뺀다
      if (rows.length) {
        const [head, ...body] = rows;
        out.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead>`
          + `<tbody>${body.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
      }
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
      if (table || (list && listTag !== "ul")) flush();
      listTag = "ul";
      (list ||= []).push(`<li>${inline(line.slice(2))}</li>`);
      continue;
    }
    const ordered = line.match(/^\d+\.\s+(.+)/);
    if (ordered) {
      if (table || (list && listTag !== "ol")) flush();
      listTag = "ol";
      (list ||= []).push(`<li>${inline(ordered[1])}</li>`);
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
  ok: "성공", error: "실패", blocked_duplicate: "중복 호출 생략", rejected: "거부", skipped: "한도 초과",
};

/** Agent 결과의 공통 하단 정보: 실패 안내, 사용한 도구, 실행 과정(접기), 소요 시간. */
function agentDetailsHtml(r) {
  const tools = r.used_tools.length
    ? r.used_tools.map((t) => `<span class="tool-chip ${t.ok ? "" : "failed"}">${escapeHtml(t.name)}${t.calls > 1 ? ` ×${t.calls}` : ""}</span>`).join("")
    : `<span class="muted">없음</span>`;
  const failures = r.failures.length
    ? `<div class="message error agent-failures"><strong>확인하지 못한 항목</strong><ul>${r.failures
        .map((f) => `<li>${escapeHtml(f.tool || "시스템")}: ${escapeHtml(f.message)}</li>`).join("")}</ul></div>`
    : "";
  const steps = r.steps.map((s) => {
    const args = s.arguments ? escapeHtml(JSON.stringify(s.arguments)) : "";
    const detail = s.error ? ` — ${escapeHtml(s.error.code)}: ${escapeHtml(s.error.message)}`
      : s.result ? ` — ${escapeHtml(JSON.stringify(s.result))}` : "";
    return `<li><span class="step-no">${s.step}</span> <code>${escapeHtml(s.tool)}</code>
      <span class="step-status ${escapeHtml(s.status)}">${AGENT_STATUS_TEXT[s.status] || escapeHtml(s.status)}</span>
      ${s.latency_ms != null ? `<span class="muted num">${s.latency_ms}ms</span>` : ""}
      <div class="step-args">${args}${detail}</div></li>`;
  }).join("");
  const stopped = { answered: "답변 완료", max_steps: "반복 한도 도달", llm_error: "모델 연결 실패" }[r.stopped_reason] || r.stopped_reason;
  return `<div class="agent-colophon">
    ${failures}
    <div class="agent-tools"><span class="muted">사용한 tool</span> ${tools}</div>
    <details class="agent-steps"><summary>실행 과정 자세히 보기 · tool ${r.steps.length}회 · 모델 ${r.llm_calls}회 · ${(r.latency_ms / 1000).toFixed(1)}초</summary>
      <p class="muted" style="margin:8px 0 4px">분류: <strong>${escapeHtml(r.type_label)}</strong> — ${escapeHtml(r.classification_reason)}</p>
      <ol class="step-list">${steps || "<li class='muted'>도구 호출 없음</li>"}</ol>
      <p class="answer-meta">종료: ${escapeHtml(stopped)} · 모델 ${escapeHtml(r.models.join(", "))} · ID ${escapeHtml(r.run_id)}</p>
    </details>
  </div>`;
}

/** 요청 유형 배지 */
function agentTypeBadge(r) {
  return `<span class="type-badge">${escapeHtml(r.type_label)}</span>`;
}
