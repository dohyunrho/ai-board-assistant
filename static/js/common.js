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
