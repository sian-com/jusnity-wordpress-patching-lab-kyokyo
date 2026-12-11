"""
教材用の架空サイト群 CMS（solution ブランチ：多層修正済み）。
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
UPLOAD_DIR = (DOCROOT / "uploads").resolve()
SERVICE_ID = "jusnity-site-cms-lab"
VARIANT = "hardened-solution"
# サーバー側で実行されうる拡張子は設置・配信ともに拒否する
EXECUTABLE_SUFFIXES = {".dyn"}
VALID_FILENAME = re.compile(r"^[A-Za-z0-9._-]+$")

app = FastAPI(title="Lab Site CMS", docs_url=None, redoc_url=None, openapi_url=None)


def connect():
    return psycopg.connect(DATABASE_URL, autocommit=True)


def record_event(actor_author_id, channel, route, decision, http_status):
    """個人情報本文・トークンを含めず、許可/拒否の事実だけを記録する。"""
    try:
        with connect() as conn:
            conn.execute(
                "INSERT INTO cms_security_events (actor_author_id, channel, route, decision, http_status)"
                " VALUES (%s, %s, %s, %s, %s)",
                (actor_author_id, channel, route, decision, int(http_status)),
            )
    except Exception:
        # 監査記録の失敗で本処理を止めない（記録は best-effort）
        pass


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


# ---------------------------------------------------------------- 投稿一覧（検証はここ1か所）
def posts_core(exclude_authors):
    raw = exclude_authors
    if isinstance(raw, list):
        candidate = ",".join(str(x) for x in raw)
    else:
        candidate = "" if raw is None else str(raw)
    if candidate != "" and not re.fullmatch(r"\d+(,\d+)*", candidate):
        return 400, {"detail": "invalid_parameter"}
    try:
        return 200, cms_core.query_posts(connect, candidate or None)
    except (ValueError, psycopg.Error):
        return 400, {"detail": "invalid_parameter"}


# ---------------------------------------------------------------- メディアのアップロード
def store_media(principal, body):
    if principal is None:
        return 401, {"detail": "authentication_required"}
    if principal.get("role") != "editor":
        return 403, {"detail": "forbidden"}
    if not isinstance(body, dict):
        return 400, {"detail": "invalid_request"}
    filename = body.get("filename")
    content = body.get("content")
    if not isinstance(filename, str) or not isinstance(content, str):
        return 400, {"detail": "invalid_request"}
    # ファイル名を基底名だけに制限し、パス脱出と実行可能拡張子を拒否する
    if not VALID_FILENAME.fullmatch(filename) or filename in (".", ".."):
        return 400, {"detail": "invalid_filename"}
    suffix = pathlib.PurePosixPath(filename).suffix.lower()
    if suffix in EXECUTABLE_SUFFIXES:
        return 400, {"detail": "executable_upload_rejected"}
    target = (UPLOAD_DIR / filename).resolve()
    if target.parent != UPLOAD_DIR:
        return 400, {"detail": "invalid_filename"}
    target.write_text(content, encoding="utf-8")
    return 201, {"stored": os.path.relpath(str(target), str(DOCROOT))}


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
    status, body = posts_core(exclude_authors)
    decision = "allowed" if status == 200 else "denied_invalid"
    record_event(None, "direct", "/api/posts", decision, status)
    return json_resp(status, body)


@app.post("/api/media")
async def api_media(request: Request):
    principal = resolve_principal(request)
    try:
        body = await request.json()
    except Exception:
        body = None
    status, resp = store_media(principal, body)
    decision = {201: "allowed", 401: "denied_unauthenticated", 403: "denied_forbidden"}.get(status, "denied_invalid")
    record_event(principal.get("author_id") if principal else None, "direct", "/api/media", decision, status)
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

    def posts_handler(p, sub, ch):
        status, body = posts_core((sub.get("params") or {}).get("exclude_authors"))
        record_event(p.get("author_id") if p else None, "batch", "/api/posts",
                     "allowed" if status == 200 else "denied_invalid", status)
        return status, body

    def media_handler(p, sub, ch):
        # 保護判定で編集者であることは確認済み。ここでも同じ検証関数を通す
        status, body = store_media(p, sub.get("body"))
        record_event(p.get("author_id") if p else None, "batch", "/api/media",
                     "allowed" if status == 201 else "denied_invalid", status)
        return status, body

    routes = {
        ("GET", "/api/posts"): posts_handler,
        ("POST", "/api/media"): media_handler,
    }
    protected = frozenset({("POST", "/api/media")})
    responses = cms_core.dispatch_batch(reqs, principal, routes, protected, on_event=record_event)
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
    # 実行可能拡張子は実行せず、ただのテキストとして返す（サーバー側実行を無効化）
    if target.suffix.lower() == ".html":
        return Response(target.read_bytes(), media_type="text/html; charset=utf-8")
    return PlainTextResponse(target.read_text(encoding="utf-8"))
