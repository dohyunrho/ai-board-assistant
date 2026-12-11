"""Flask 진입점.

실행: .venv\\Scripts\\python app.py  →  http://localhost:5000
"""
from dotenv import load_dotenv

load_dotenv()  # db.py, tmdb.py가 환경 변수를 읽기 전에 .env를 먼저 불러온다.

import os  # noqa: E402
import threading  # noqa: E402

from flask import Flask, send_from_directory  # noqa: E402

from api.agent import bp as agent_bp  # noqa: E402
from api.errors import register_error_handlers  # noqa: E402
from api.movies import bp as movies_bp  # noqa: E402
from api.posts import bp as posts_bp  # noqa: E402
from api.rag import bp as rag_bp  # noqa: E402
from db import ensure_comment_ids, ensure_indexes  # noqa: E402

PAGES_DIR = "static/pages"


def create_app():
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.json.ensure_ascii = False  # 응답 JSON에서 한글을 \uXXXX로 바꾸지 않는다.

    app.register_blueprint(posts_bp)
    app.register_blueprint(movies_bp)
    app.register_blueprint(rag_bp)
    app.register_blueprint(agent_bp)
    register_error_handlers(app)

    # 화면은 HTML 파일을 그대로 내려주고, 데이터는 각 화면의 JS가 fetch로 API에서 가져온다.
    @app.get("/")
    def page_index():
        return send_from_directory(PAGES_DIR, "index.html")

    @app.get("/posts/<post_id>")
    def page_post(post_id):
        return send_from_directory(PAGES_DIR, "post.html")

    @app.get("/write")
    def page_write():
        return send_from_directory(PAGES_DIR, "write.html")

    @app.get("/movies")
    def page_movies():
        return send_from_directory(PAGES_DIR, "movies.html")

    @app.get("/movies/<int:tmdb_id>")
    def page_movie(tmdb_id):
        return send_from_directory(PAGES_DIR, "movie.html")

    @app.get("/assistant")
    def page_assistant():
        return send_from_directory(PAGES_DIR, "assistant.html")

    return app


app = create_app()


def warm_up_agent():
    """Agent가 쓰는 MCP 서버를 미리 띄워 둔다(백그라운드, 5초 안팎). 첫 AI 요청이 그만큼 덜 기다린다.
    디버그 모드에서는 코드를 감시하는 부모 프로세스와 실제로 요청을 받는 자식 프로세스가 따로 있다.
    자식(WERKZEUG_RUN_MAIN=true)에서만 띄운다. 실패해도 첫 요청 때 다시 시도하므로 여기서는 조용히 넘어간다."""
    if os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return
    from agent.mcp_client import MCPUnavailable, shared_connection

    def connect():
        try:
            shared_connection().connect()
        except MCPUnavailable:
            pass
    threading.Thread(target=connect, name="mcp-warm-up", daemon=True).start()

if __name__ == "__main__":
    ensure_indexes()
    ensure_comment_ids()  # 예전 댓글에 수정·삭제용 ID 채우기 (이미 있으면 아무것도 안 함)
    warm_up_agent()
    app.run(debug=True, port=5000)
