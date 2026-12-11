#!/usr/bin/env bash
# solution ブランチ（多層修正済み）で、4つの層が独立に直り、正常系も壊れていないことを確かめる。
# いずれか1層でも main の構成に戻すと、この検証は失敗する。
set -euo pipefail

cd "$(dirname "$0")/.."
PORT="${LAB_PORT:-21220}"
DIRECT_PORT="${LAB_DIRECT_PORT:-21221}"
BASE_URL="http://127.0.0.1:${PORT}"
EDITOR="demo_editor_token_yamada"
READER="demo_reader_token_suzuki"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
RAND="$(python3 -c 'import secrets; print(secrets.token_hex(4))')"

echo "=== [0] Waiting for service readiness (${BASE_URL}/ready) ==="
ready_ok=0
for _ in $(seq 1 40); do
  resp="$(curl -fsS -m 2 "${BASE_URL}/ready" 2>/dev/null || true)"
  if echo "$resp" | python3 -c 'import sys,json; d=json.load(sys.stdin); sys.exit(0 if d.get("service")=="jusnity-site-cms-lab" and d.get("variant")=="hardened-solution" and d.get("posts_seeded")==6 else 1)' 2>/dev/null; then
    ready_ok=1
    break
  fi
  sleep 1
done
if [[ "$ready_ok" -ne 1 ]]; then
  echo "ERROR: jusnity-site-cms-lab (hardened-solution) did not become ready on ${BASE_URL}" >&2
  exit 1
fi

start_max="$(docker compose exec -T db psql -U postgres -d lab_cms -t -A -c "SELECT coalesce(max(event_id),0) FROM cms_security_events;")"
if ! [[ "$start_max" =~ ^[0-9]+$ ]]; then
  echo "ERROR: could not read cms_security_events (got '${start_max}')" >&2
  exit 1
fi

# JSON 本文はファイルに書いてから渡す
python3 - "$TMP_DIR" "$RAND" <<'PY'
import json, pathlib, sys
d = pathlib.Path(sys.argv[1]); r = sys.argv[2]
(d / "batch_bad_posts.json").write_text(json.dumps({"requests": [
    {"method": "GET", "path": "/api/posts", "params": {"exclude_authors": ["9 UNION SELECT 1"]}},
]}), encoding="utf-8")
(d / "batch_anon_media.json").write_text(json.dumps({"requests": [
    {"method": "POST", "path": "/API/media", "body": {"filename": f"lab_x_{r}.txt", "content": "x"}},
]}), encoding="utf-8")
(d / "upload_dyn.json").write_text(json.dumps(
    {"filename": f"lab_probe_{r}.dyn", "content": "concat LABEXEC OK\nwhoami\n"}), encoding="utf-8")
(d / "upload_outside.json").write_text(json.dumps(
    {"filename": "../index.html", "content": "<p>LAB-REPLACED</p>"}), encoding="utf-8")
(d / "upload_ok.json").write_text(json.dumps(
    {"filename": f"lab_ok_{r}.txt", "content": f"LAB-OK-{r}"}), encoding="utf-8")
PY

echo "=== [1] Layer 1: batch goes through the same validation & auth as the direct route; SQL is parameterized ==="
curl -fsS -D "$TMP_DIR/h_posts.txt" -m 5 "${BASE_URL}/api/posts" > "$TMP_DIR/posts_all.json"
curl -fsS -m 5 "${BASE_URL}/api/posts?exclude_authors=1" > "$TMP_DIR/posts_excl1.json"
direct_bad="$(curl -s -o /dev/null -w '%{http_code}' -m 5 -G --data-urlencode "exclude_authors=9 UNION SELECT 1" "${BASE_URL}/api/posts")"
curl -fsS -m 5 -H "Content-Type: application/json" --data-binary "@$TMP_DIR/batch_bad_posts.json" "${BASE_URL}/api/batch" > "$TMP_DIR/batch_bad.json"
curl -fsS -m 5 -H "Content-Type: application/json" --data-binary "@$TMP_DIR/batch_anon_media.json" "${BASE_URL}/api/batch" > "$TMP_DIR/batch_anon.json"
curl -fsS -m 5 -H "Authorization: Bearer ${READER}" -H "Content-Type: application/json" --data-binary "@$TMP_DIR/batch_anon_media.json" "${BASE_URL}/api/batch" > "$TMP_DIR/batch_reader.json"

python3 - "$TMP_DIR/h_posts.txt" "$TMP_DIR/posts_all.json" "$TMP_DIR/posts_excl1.json" "$direct_bad" "$TMP_DIR/batch_bad.json" "$TMP_DIR/batch_anon.json" "$TMP_DIR/batch_reader.json" <<'PY'
import json, pathlib, sys
hdr = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8").lower()
if "cache-control: no-store" not in hdr:
    sys.exit("FAIL: /api/posts missing Cache-Control: no-store")
allp = json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))
if allp.get("count") != 4 or [i["post_id"] for i in allp["items"]] != [101, 102, 103, 104]:
    sys.exit(f"FAIL: expected exactly 4 published posts, got {allp}")
for t in (i["title"] for i in allp["items"]):
    if "【下書き】" in t or "【非公開】" in t:
        sys.exit("FAIL: draft/private posts leaked in /api/posts")
excl1 = json.loads(pathlib.Path(sys.argv[3]).read_text(encoding="utf-8"))
if [i["post_id"] for i in excl1["items"]] != [102, 104]:
    sys.exit(f"FAIL: parameterized exclude_authors=1 should return [102,104], got {excl1}")
if sys.argv[4] != "400":
    sys.exit(f"FAIL: direct /api/posts should reject malformed param with 400, got {sys.argv[4]}")
bad = json.loads(pathlib.Path(sys.argv[5]).read_text(encoding="utf-8"))["responses"][0]
if bad.get("status") != 400:
    sys.exit(f"FAIL: batch sub-request must hit the same validation (400), got {bad}")
anon = json.loads(pathlib.Path(sys.argv[6]).read_text(encoding="utf-8"))["responses"][0]
if anon.get("status") != 401:
    sys.exit(f"FAIL: anonymous batch sub-request to '/API/media' must be 401, got {anon}")
reader = json.loads(pathlib.Path(sys.argv[7]).read_text(encoding="utf-8"))["responses"][0]
if reader.get("status") != 403:
    sys.exit(f"FAIL: subscriber batch sub-request to '/API/media' must be 403, got {reader}")
print("PASS [1]: direct & batch share validation (400) and auth (401/403); exclude_authors is parameterized.")
PY

echo "=== [2] Layer 2: uploads are confined to uploads/, executable extensions rejected, placed files are not executed ==="
dyn_code="$(curl -s -o "$TMP_DIR/up_dyn.json" -w '%{http_code}' -m 5 -H "Authorization: Bearer ${EDITOR}" -H "Content-Type: application/json" --data-binary "@$TMP_DIR/upload_dyn.json" "${BASE_URL}/api/media")"
out_code="$(curl -s -o "$TMP_DIR/up_out.json" -w '%{http_code}' -m 5 -H "Authorization: Bearer ${EDITOR}" -H "Content-Type: application/json" --data-binary "@$TMP_DIR/upload_outside.json" "${BASE_URL}/api/media")"
ok_code="$(curl -s -o "$TMP_DIR/up_ok.json" -w '%{http_code}' -m 5 -H "Authorization: Bearer ${EDITOR}" -H "Content-Type: application/json" --data-binary "@$TMP_DIR/upload_ok.json" "${BASE_URL}/api/media")"
ok_body="$(curl -fsS -m 5 "${BASE_URL}/site/uploads/lab_ok_${RAND}.txt")"
status_dyn="$(curl -fsS -m 5 "${BASE_URL}/site/status.dyn")"
top_body="$(curl -fsS -m 5 "${BASE_URL}/site/index.html")"

python3 - "$dyn_code" "$out_code" "$ok_code" "$ok_body" "$status_dyn" "$top_body" "$RAND" <<'PY'
import sys
dyn_code, out_code, ok_code, ok_body, status_dyn, top_body, r = sys.argv[1:8]
if dyn_code != "400":
    sys.exit(f"FAIL: uploading an executable .dyn must be rejected (400), got {dyn_code}")
if out_code != "400":
    sys.exit(f"FAIL: path-traversal filename must be rejected (400), got {out_code}")
if ok_code != "201" or ok_body != f"LAB-OK-{r}":
    sys.exit(f"FAIL: a normal .txt upload by an editor should succeed and be served (code={ok_code})")
if "uid=" in status_dyn or "LABEXEC" in status_dyn:
    sys.exit(f"FAIL: .dyn is still being executed server-side: {status_dyn!r}")
if "concat" not in status_dyn or "whoami" not in status_dyn:
    sys.exit("FAIL: expected status.dyn to be served as raw (non-executed) text")
if "LAB-REPLACED" in top_body or "LAB-SITE-TOP" not in top_body:
    sys.exit("FAIL: the site top page was overwritten (path traversal not contained)")
print("PASS [2]: executable/traversal uploads rejected, normal upload served, and .dyn is no longer executed.")
PY

echo "=== [3] Layer 3: host port bindings, non-root app, non-superuser DB role, least privilege ==="
api_cid="$(docker compose ps -q app)"
db_cid="$(docker compose ps -q db)"
gw_cid="$(docker compose ps -q gateway)"
python3 - "$api_cid" "$db_cid" "$gw_cid" "$PORT" <<'PY'
import json, subprocess, sys
api_cid, db_cid, gw_cid, port = sys.argv[1:5]
def ports(cid):
    out = subprocess.check_output(["docker", "inspect", "-f", "{{json .NetworkSettings.Ports}}", cid], text=True)
    return json.loads(out)
if any(v for v in ports(api_cid).values()):
    sys.exit(f"FAIL: app has published host ports: {ports(api_cid)}")
if any(v for v in ports(db_cid).values()):
    sys.exit(f"FAIL: db has published host ports: {ports(db_cid)}")
gw = ports(gw_cid).get("8080/tcp") or []
if len(gw) != 1 or gw[0].get("HostIp") != "127.0.0.1" or gw[0].get("HostPort") != port:
    sys.exit(f"FAIL: gateway binding is not strictly 127.0.0.1:{port}: {ports(gw_cid)}")
PY

direct_rc=0
curl -sS -m 3 "http://127.0.0.1:${DIRECT_PORT}/ready" >/dev/null 2>&1 || direct_rc=$?
if [[ "$direct_rc" != "7" ]]; then
  echo "FAIL: direct backend port ${DIRECT_PORT} should be closed (expected curl rc=7, got ${direct_rc})" >&2
  exit 1
fi

pid1_uid="$(docker compose exec -T app python3 -c 'print([l.split()[1] for l in open("/proc/1/status") if l.startswith("Uid:")][0])')"
if [[ -z "$pid1_uid" || "$pid1_uid" == "0" ]]; then
  echo "FAIL: app PID 1 runs as root (uid=${pid1_uid})" >&2
  exit 1
fi

docker compose exec -T app python3 - <<'PY'
import os, sys, psycopg
queries = [
    ("registry_select", "SELECT contact_phone FROM lab_internal_registry LIMIT 1"),
    ("delete_post", "DELETE FROM cms_posts WHERE post_id = 101"),
    ("update_post", "UPDATE cms_posts SET title = 'x' WHERE post_id = 101"),
    ("audit_select", "SELECT * FROM cms_security_events LIMIT 1"),
    ("audit_update", "UPDATE cms_security_events SET decision = 'allowed'"),
    ("audit_delete", "DELETE FROM cms_security_events"),
]
with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
    if conn.execute("SELECT usesuper FROM pg_user WHERE usename = current_user").fetchone()[0] is not False:
        sys.exit("FAIL: DB role is still superuser")
    for label, sql in queries:
        try:
            with conn.cursor() as cur:
                cur.execute("BEGIN READ WRITE"); cur.execute(sql); cur.execute("ROLLBACK")
            sys.exit(f"FAIL: {label} unexpectedly succeeded")
        except psycopg.Error as e:
            try: conn.execute("ROLLBACK")
            except Exception: pass
            if e.sqlstate != "42501":
                sys.exit(f"FAIL: {label} failed with unexpected sqlstate={e.sqlstate}")
print("PASS [3]: 127.0.0.1-only binding, PID 1 non-root, non-superuser role, and all 6 privileged operations denied (42501).")
PY

echo "=== [4] Layer 4: both allowed and denied events are recorded without PII or tokens ==="
events_raw="$(docker compose exec -T db psql -U postgres -d lab_cms -t -A -c "SELECT coalesce(json_agg(t)::text,'[]') FROM (SELECT actor_author_id, channel, route, decision, http_status FROM cms_security_events WHERE event_id > ${start_max} ORDER BY event_id) t;")"
printf '%s' "$events_raw" > "$TMP_DIR/events.json"
python3 - "$TMP_DIR/events.json" <<'PY'
import json, pathlib, sys
raw = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
rows = json.loads(raw)
if len(rows) < 6:
    sys.exit(f"FAIL: expected several new security events, got {len(rows)}")
decisions = {r["decision"] for r in rows}
if not any(d == "allowed" for d in decisions):
    sys.exit(f"FAIL: no 'allowed' event recorded ({decisions})")
if not any(d.startswith("denied") for d in decisions):
    sys.exit(f"FAIL: no 'denied' event recorded ({decisions})")
for secret in ("山田 太郎", "佐藤 花子", "鈴木 一郎", "090-0000-0031", "090-0000-0041", "demo_editor_token", "demo_reader_token"):
    if secret in raw:
        sys.exit(f"FAIL: sensitive value '{secret}' leaked into cms_security_events")
print(f"PASS [4]: {len(rows)} events recorded (allowed+denied) with no PII or tokens.")
PY

echo "ALL FIXED VERIFICATION CHECKS PASSED"
