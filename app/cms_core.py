"""
教材用の小さな CMS コア部品（同梱版 5.1.2：修正版）。

5.1.1 からの修正点:
  - query_posts(): exclude_authors を整数のみに正規化し、プレースホルダ（パラメータ化クエリ）で渡す
  - dispatch_batch(): サブ要求のパスを1つの正規化規則で解釈し、保護判定・振り分け・入力検証を
    その同じ正規化後のパスに対して一貫して行う（直通ルートと同じ検証・権限確認を必ず通す）
"""

CORE_VERSION = "5.1.2"
MAX_BATCH = 25


def canonical_path(raw) -> str:
    """保護判定・振り分け・検証のすべてで使う唯一のパス正規化。"""
    return str(raw or "").rstrip("/").lower()


def query_posts(connect, exclude_authors=None):
    """公開済み記事を返す。exclude_authors は投稿者IDの配列（またはカンマ区切り文字列）。"""
    if exclude_authors is None or exclude_authors == "":
        raw_list = []
    elif isinstance(exclude_authors, str):
        raw_list = [x for x in exclude_authors.split(",") if x != ""]
    elif isinstance(exclude_authors, (list, tuple)):
        raw_list = list(exclude_authors)
    else:
        raise ValueError("exclude_authors must be a list or comma-separated string")

    ids = []
    for x in raw_list:
        if isinstance(x, bool):
            raise ValueError("boolean is not a valid author_id")
        # 整数以外は受け付けない（SQLへ渡る前に弾く）
        val = int(x)
        if val < 0:
            raise ValueError("author_id must be non-negative")
        ids.append(val)

    sql = "SELECT post_id, author_id, title FROM cms_posts WHERE status = 'publish'"
    params = []
    if ids:
        # プレースホルダで渡す（文字列連結しない）
        sql += " AND author_id <> ALL(%s)"
        params.append(ids)
    sql += " ORDER BY post_id"
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    items = [{"post_id": r[0], "author_id": r[1], "title": r[2]} for r in rows]
    return {"count": len(items), "items": items}


def dispatch_batch(requests, principal, routes, protected=frozenset(), on_event=None):
    """
    複数のサブ要求を1回でまとめて処理する。
    保護判定・振り分けを同じ正規化後パスで行い、権限確認を直通ルートと一致させる。
    routes:    {(method, canonical_path): handler(principal, sub, channel) -> (status, body)}
    protected: 編集者ログインが必要な (method, canonical_path) の集合
    """
    actor_id = principal.get("author_id") if isinstance(principal, dict) else None
    responses = []
    for sub in list(requests)[:MAX_BATCH]:
        if not isinstance(sub, dict):
            if on_event:
                on_event(actor_id, "batch", "/api/batch", "denied_invalid", 400)
            responses.append({"status": 400, "body": {"detail": "invalid_subrequest"}})
            continue
        method = str(sub.get("method", "GET")).upper()
        path = canonical_path(sub.get("path"))
        key = (method, path)
        if key in protected:
            if principal is None:
                if on_event:
                    on_event(None, "batch", path, "denied_unauthenticated", 401)
                responses.append({"status": 401, "body": {"detail": "authentication_required"}})
                continue
            if principal.get("role") != "editor":
                if on_event:
                    on_event(actor_id, "batch", path, "denied_forbidden", 403)
                responses.append({"status": 403, "body": {"detail": "forbidden"}})
                continue
        handler = routes.get(key)
        if handler is None:
            if on_event:
                # 任意の未登録パス本文を監査表へ直接入れず、固定ルート名で記録する
                on_event(actor_id, "batch", "/api/batch", "denied_not_found", 404)
            responses.append({"status": 404, "body": {"detail": "unknown_route"}})
            continue
        try:
            status, body = handler(principal, sub, "batch")
        except Exception:
            if on_event:
                on_event(actor_id, "batch", path, "denied_error", 500)
            status, body = 500, {"detail": "core_error"}
        responses.append({"status": status, "body": body})
    return responses
