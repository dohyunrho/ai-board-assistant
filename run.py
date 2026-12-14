"""서버를 한 번에 띄운다: 실행 전에 필요한 준비를 확인하고, 빠진 것은 채운 뒤 서버를 켠다.

실행:
    start.bat                         # 탐색기에서 더블클릭해도 된다 (가상환경도 알아서 만든다)
    .venv\\Scripts\\python run.py       # 가상환경이 이미 있을 때
    .venv\\Scripts\\python run.py --port 5050 --no-browser

순서
  1. .env 확인         없으면 .env.example을 복사하고 키를 채우라고 안내한 뒤 멈춘다
  2. MongoDB 연결      안 되면 서비스 켜는 방법을 안내하고 멈춘다
  3. 게시글            하나도 없으면 seed/posts.json을 넣는다
  4. RAG 색인          비었거나, 게시글 수와 맞지 않거나, 임베딩 모델이 바뀌었으면 다시 만든다
                       (실패해도 게시판은 쓸 수 있으므로 경고만 하고 계속한다)
  5. 포트              이미 쓰고 있으면 다음 빈 포트를 고른다
  6. 서버 실행         브라우저도 연다

코드를 고치면 서버가 저절로 다시 켜진다(Flask debug 모드). 그때는 위 점검을 다시 하지 않는다.
"""
import argparse
import os
import shutil
import socket
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

# Flask debug 모드는 코드가 바뀌면 이 파일을 자식 프로세스로 다시 실행한다. 자식에서는 점검을 건너뛴다.
IS_RELOAD = os.environ.get("WERKZEUG_RUN_MAIN") == "true"


def say(mark, text):
    """OK 정상 / !! 경고(계속 진행) / .. 작업 중 / XX 멈춤"""
    print(f"  [{mark}] {text}", flush=True)


def stop(text):
    say("XX", text)
    print("\n서버를 켜지 못했습니다. 위 안내대로 고친 뒤 다시 실행하세요.")
    sys.exit(1)


def check_env():
    env = ROOT / ".env"
    if not env.exists():
        shutil.copy(ROOT / ".env.example", env)
        stop(".env가 없어서 .env.example을 복사해 만들었습니다. "
             ".env를 열어 TMDB_API_KEY와 DEEPINFRA_API_KEY를 채우세요.")

    from dotenv import load_dotenv
    load_dotenv(env)

    # 키 값은 출력하지 않고, 있는지만 알려 준다.
    has_llm = bool(os.getenv("DEEPINFRA_API_KEY", "").strip())
    say("OK" if has_llm else "!!", "LLM 키: DEEPINFRA" if has_llm else "DEEPINFRA_API_KEY가 없습니다 (AI 기능을 쓸 수 없습니다)")
    if not os.getenv("TMDB_API_KEY"):
        say("!!", "TMDB_API_KEY가 없습니다. 영화 검색·탐색이 동작하지 않습니다.")
    if not os.getenv("ADMIN_PASSWORD"):
        say("!!", "ADMIN_PASSWORD가 비어 있습니다. seed 글은 수정·삭제할 수 없습니다(.env에 넣으면 됩니다).")


def check_mongo():
    from db import ensure_comment_ids, ensure_indexes, get_db
    try:
        get_db().client.admin.command("ping")
    except Exception:  # noqa: BLE001
        stop(f"MongoDB({os.getenv('MONGO_URI', 'mongodb://localhost:27017')})에 연결하지 못했습니다.\n"
             "     Windows 서비스로 설치했다면 관리자 PowerShell에서: Start-Service MongoDB")
    ensure_indexes()
    fixed = ensure_comment_ids()
    say("OK", f"MongoDB 연결 (DB: {get_db().name})" + (f", 댓글 ID를 채운 글 {fixed}개" if fixed else ""))


def check_posts():
    from db import posts_collection
    count = posts_collection().count_documents({})
    if count:
        say("OK", f"게시글 {count}개")
        return count
    say("..", "게시글이 없어서 seed 데이터를 넣습니다")
    import subprocess
    subprocess.run([sys.executable, str(ROOT / "seed" / "load_seed.py")], check=True)
    count = posts_collection().count_documents({})
    say("OK", f"게시글 {count}개")
    return count


def check_index(post_count):
    import llm
    from rag import index
    try:
        col = index._collection()
        indexed_posts = {m["post_id"] for m in col.get(include=["metadatas"])["metadatas"]}
        model = (col.metadata or {}).get("embedding_model")
        reason = None
        if not indexed_posts:
            reason = "색인이 비어 있습니다"
        elif model and model != llm.embedding_model():
            reason = f"임베딩 모델이 바뀌었습니다 ({model} → {llm.embedding_model()})"
        elif len(indexed_posts) != post_count:
            reason = f"색인된 글 {len(indexed_posts)}개와 게시글 {post_count}개가 다릅니다"
        if not reason:
            say("OK", f"RAG 색인 (글 {len(indexed_posts)}개, chunk {col.count()}개, {model})")
            return
        say("..", f"{reason}. 색인을 다시 만듭니다 (임베딩 비용 $0.001 미만)")
        result = index.rebuild_index()
        say("OK", f"RAG 색인을 만들었습니다 (글 {result['posts']}개, chunk {result['chunks']}개)")
    except Exception as err:  # noqa: BLE001
        say("!!", f"RAG 색인을 확인·생성하지 못했습니다: {str(err)[:200]}")
        say("  ", "게시판은 쓸 수 있지만 AI 도우미는 동작하지 않습니다. 나중에: .venv\\Scripts\\python -m rag.index --rebuild")


def port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def pick_port(wanted):
    port = wanted
    while port_in_use(port):
        port += 1
        if port > wanted + 20:
            stop(f"{wanted}~{port} 포트가 모두 사용 중입니다. --port로 다른 포트를 고르세요.")
    if port != wanted:
        say("!!", f"{wanted} 포트를 이미 다른 프로그램(먼저 켠 서버일 수 있음)이 쓰고 있어서 {port} 포트로 켭니다")
    return port


def main():
    parser = argparse.ArgumentParser(description="점검 후 게시판 서버 실행")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--no-browser", action="store_true", help="브라우저를 자동으로 열지 않는다")
    parser.add_argument("--skip-index", action="store_true", help="RAG 색인 점검을 건너뛴다")
    args = parser.parse_args()

    if IS_RELOAD:
        # 다시 켜질 때는 부모 프로세스가 정한 포트를 그대로 쓴다.
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
        port = int(os.environ["BOARD_PORT"])
    else:
        print("실행 전 점검")
        check_env()
        check_mongo()
        post_count = check_posts()
        if not args.skip_index:
            check_index(post_count)
        wanted_port = args.port if args.port is not None else int(os.getenv("PORT") or 5000)
        port = pick_port(wanted_port)
        os.environ["BOARD_PORT"] = str(port)  # 자식 프로세스(다시 켜질 때)에 넘긴다
        url = f"http://localhost:{port}"
        print(f"\n서버를 켭니다: {url}   (끄려면 이 창에서 Ctrl+C)\n", flush=True)
        if not args.no_browser:
            threading.Timer(1.5, webbrowser.open, args=[url]).start()

    from app import app, warm_up_agent
    warm_up_agent()
    app.run(debug=True, port=port)


if __name__ == "__main__":
    main()
