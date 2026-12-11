"""
教材用の小さな CMS コア部品（同梱版 5.1.1）。

サイト運用者が「外部から入手してそのまま使っている部品」という想定の模擬コードです。
実在の CMS 製品のコードではありません。

既知の不具合（この版の時点で、開発元が修正版 5.1.2 を公開済みという教材上の設定）:
  - query_posts(): exclude_authors（投稿者IDの配列）を SQL 文字列へそのまま連結している
  - dispatch_batch(): バッチ要求の中の個別ルートを、保護対象の判定とは別の規則（末尾スラッシュ除去・小文字化）
    で解釈しているため、保護判定をすり抜けたうえ、ルート側の入力検証も通らずに内部処理へ届く
"""

CORE_VERSION = "5.1.1"
MAX_BATCH = 25


def query_posts(connect, exclude_authors=None):
    """公開済み記事を返す。exclude_authors は投稿者IDの配列（またはカンマ区切り文字列）。"""
    if isinstance(exclude_authors, str):
        exclude_authors = [x for x in exclude_authors.split(",") if x]
    sql = "SELECT post_id, author_id, title FROM cms_posts WHERE status = 'publish'"
    if exclude_authors:
        # 不具合：配列の各要素を検証せずに SQL 文字列へ連結している
        sql += " AND author_id NOT IN (" + ", ".join(str(x) for x in exclude_authors) + ")"
    sql += " ORDER BY post_id"
    with connect() as conn:
        rows = conn.execute(sql).fetchall()
    items = [{"post_id": r[0], "author_id": r[1], "title": r[2]} for r in rows]
    return {"count": len(items), "items": items}


def dispatch_batch(requests, principal, routes, protected=frozenset(), on_unknown=None):
    """
    複数のサブ要求を1回でまとめて処理する。
    routes:    {(method, path): handler(principal, sub, channel) -> (status, body)}
    protected: 編集者ログインが必要な (method, path) の集合
    """
    responses = []
    for sub in list(requests)[:MAX_BATCH]:
        if not isinstance(sub, dict):
            responses.append({"status": 400, "body": {"detail": "invalid_subrequest"}})
            continue
        method = str(sub.get("method", "GET")).upper()
        raw_path = str(sub.get("path", ""))
        # 保護判定は「受け取ったままのパス」で行う
        if (method, raw_path) in protected:
            if principal is None:
                responses.append({"status": 401, "body": {"detail": "authentication_required"}})
                continue
            if principal.get("role") != "editor":
                responses.append({"status": 403, "body": {"detail": "forbidden"}})
                continue
        # 不具合：振り分けは「末尾スラッシュ除去＋小文字化」した別の解釈で行う
        route = raw_path.rstrip("/").lower()
        handler = routes.get((method, route))
        if handler is None:
            if on_unknown is not None:
                on_unknown(principal, method, raw_path)
            responses.append({"status": 404, "body": {"detail": "unknown_route"}})
            continue
        try:
            status, body = handler(principal, sub, "batch")
        except Exception:
            # バッチは1件ずつ結果を集める（1件の失敗で全体を止めない）
            status, body = 500, {"detail": "core_error"}
        responses.append({"status": status, "body": body})
    return responses
