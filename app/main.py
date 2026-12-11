"""
教材用の架空サイト群 CMS（main ブランチ：脆弱な構成）。
実在の組織・製品とは関係ありません。127.0.0.1 限定のローカル演習専用です。
"""
import os
import pathlib
import re

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response

import cms_core

DATABASE_URL = os.environ["DATABASE_URL"]
DOCROOT = pathlib.Path("/srv/site").resolve()
UPLOAD_DIR = DOCROOT / "uploads"
SERVICE_ID = "jusnity-site-cms-lab"
VARIANT = "vulnerable-main"

app = FastAPI(title="Lab Site CMS", docs_url=None, redoc_url=None, openapi_url=None)


def connect():
    return psycopg.connect(DATABASE_URL, autocommit=True)


def resolve_principal(request: Request):
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        return None
    token = auth[len("Bearer "):].strip()
    if not token:
        return None
    with connect() as conn:
        row = conn.execute("SELECT author_id, role FROM cms_api_tokens WHERE token = %s", (token,)).fetchone()
    return {"author_id": row[0], "role": row[1]} if row else None


def json_resp(status: int, body) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- 動的ページ（模擬インタプリタ）
def render_dynamic(path: pathlib.Path) -> str:
    """
    .dyn ファイルを「サーバー側で実行されるページ」として解釈する教材用の小さなインタプリタ。
    対応命令：echo <文字列> / concat <a> <b> / whoami
    （実在のスクリプト言語の代わり。ファイルを置かれると実行されてしまう構造を見せるためのもの）
    """
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if not parts:
            continue
        if parts[0] == "echo":
            out.append(" ".join(parts[1:]))
        elif parts[0] == "concat" and len(parts) == 3:
            out.append(parts[1] + parts[2])
        elif parts[0] == "whoami":
            out.append(f"uid={os.getuid()}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- 投稿一覧
def posts_direct(raw):
    # ルート側の入力検証（数字のカンマ区切りのみ）
    if raw not in (None, "") and not re.fullmatch(r"\d+(,\d+)*", str(raw)):
        return 400, {"detail": "invalid_parameter"}
    return 200, cms_core.query_posts(connect, raw)


# ---------------------------------------------------------------- メディアのアップロード
def store_media(body):
    if not isinstance(body, dict):
        return 400, {"detail": "invalid_request"}
    filename = body.get("filename")
    content = body.get("content")
    if not isinstance(filename, str) or not filename or not isinstance(content, str):
        return 400, {"detail": "invalid_request"}
    # 設定の穴：ファイル名・拡張子を確認せず、公開ディレクトリ配下へそのまま書き込む
    target = os.path.join(str(UPLOAD_DIR), filename)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as f:
        f.write(content)
    return 201, {"stored": os.path.relpath(target, str(DOCROOT))}


def media_direct(principal, body):
    if principal is None:
        return 401, {"detail": "authentication_required"}
    if principal["role"] != "editor":
        return 403, {"detail": "forbidden"}
    return store_media(body)


# ---------------------------------------------------------------- ルーティング
@app.get("/ready")
def ready():
    with connect() as conn:
        n = conn.execute("SELECT count(post_id) FROM cms_posts").fetchone()[0]
    return {"service": SERVICE_ID, "variant": VARIANT, "core_version": cms_core.CORE_VERSION, "posts_seeded": n}


@app.get("/", response_class=HTMLResponse)
def root():
    return HTMLResponse('<!doctype html><meta charset="utf-8"><title>Lab Site CMS</title>'
                        '<p>教材用の架空サイト群です。<a href="/site/">サイト一覧</a></p>')


@app.get("/api/posts")
def api_posts(exclude_authors: str | None = None):
    status, body = posts_direct(exclude_authors)
    return json_resp(status, body)


@app.post("/api/media")
async def api_media(request: Request):
    principal = resolve_principal(request)
    try:
        body = await request.json()
    except Exception:
        body = None
    status, resp = media_direct(principal, body)
    return json_resp(status, resp)


@app.post("/api/batch")
async def api_batch(request: Request):
    principal = resolve_principal(request)
    try:
        payload = await request.json()
    except Exception:
        payload = None
    reqs = payload.get("requests") if isinstance(payload, dict) else None
    if not isinstance(reqs, list) or not reqs:
        return json_resp(400, {"detail": "invalid_batch"})
    # バッチ専用の内部ハンドラ：ルート側の入力検証・権限確認を通さずコア処理を直接呼ぶ
    routes = {
        ("GET", "/api/posts"): lambda p, sub, ch: (200, cms_core.query_posts(connect, (sub.get("params") or {}).get("exclude_authors"))),
        ("POST", "/api/media"): lambda p, sub, ch: store_media(sub.get("body")),
    }
    protected = frozenset({("POST", "/api/media")})
    responses = cms_core.dispatch_batch(reqs, principal, routes, protected)
    return json_resp(200, {"responses": responses})


@app.get("/site/{path:path}")
def site(path: str):
    target = (DOCROOT / path).resolve()
    if target != DOCROOT and DOCROOT not in target.parents:
        return json_resp(404, {"detail": "not_found"})
    if target.is_dir():
        target = target / "index.html"
    if not target.is_file():
        return json_resp(404, {"detail": "not_found"})
    if target.suffix == ".dyn":
        # 設定の穴：アップロード先を含む公開ディレクトリのどこに置かれた .dyn でも実行する
        return PlainTextResponse(render_dynamic(target))
    media_type = "text/html; charset=utf-8" if target.suffix == ".html" else "text/plain; charset=utf-8"
    return Response(target.read_bytes(), media_type=media_type)
