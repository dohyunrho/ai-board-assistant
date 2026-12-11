"""Flask 진입점.

실행: .venv\\Scripts\\python app.py  →  http://localhost:5000
"""
from dotenv import load_dotenv

load_dotenv()  # db.py, tmdb.py가 환경 변수를 읽기 전에 .env를 먼저 불러온다.

from flask import Flask, send_from_directory  # noqa: E402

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

if __name__ == "__main__":
    ensure_indexes()
    ensure_comment_ids()  # 예전 댓글에 수정·삭제용 ID 채우기 (이미 있으면 아무것도 안 함)
    app.run(debug=True, port=5000)
