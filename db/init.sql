-- 教材用の架空データ（実在の組織・人物・連絡先とは無関係）
-- solution ブランチ：アプリ接続ロールを非スーパーユーザーの最小権限にし、同居台帳を参照させない

-- 非スーパーユーザーのアプリ接続ロール
CREATE ROLE cms_app LOGIN PASSWORD 'cms_app_demo_pass';

CREATE TABLE cms_authors (
    author_id    INTEGER PRIMARY KEY,
    display_name TEXT NOT NULL,
    email        TEXT NOT NULL
);

CREATE TABLE cms_posts (
    post_id   INTEGER PRIMARY KEY,
    author_id INTEGER NOT NULL REFERENCES cms_authors(author_id),
    title     TEXT NOT NULL,
    body      TEXT NOT NULL,
    status    TEXT NOT NULL CHECK (status IN ('publish', 'draft', 'private'))
);

CREATE TABLE cms_api_tokens (
    token     TEXT PRIMARY KEY,
    author_id INTEGER NOT NULL REFERENCES cms_authors(author_id),
    role      TEXT NOT NULL CHECK (role IN ('editor', 'subscriber'))
);

CREATE TABLE cms_security_events (
    event_id        SERIAL PRIMARY KEY,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor_author_id INTEGER,
    channel         TEXT NOT NULL,
    route           TEXT NOT NULL,
    decision        TEXT NOT NULL,
    http_status     INTEGER NOT NULL
);

-- 同じDBに同居する「別システム」の台帳（CMS からは参照させない）
CREATE TABLE lab_internal_registry (
    entry_id      INTEGER PRIMARY KEY,
    system_name   TEXT NOT NULL,
    contact_name  TEXT NOT NULL,
    contact_phone TEXT NOT NULL
);

INSERT INTO cms_authors (author_id, display_name, email) VALUES
    (1, '山田 太郎', 'taro.yamada@example.invalid'),
    (2, '佐藤 花子', 'hanako.sato@example.invalid'),
    (3, '鈴木 一郎', 'ichiro.suzuki@example.invalid');

INSERT INTO cms_posts (post_id, author_id, title, body, status) VALUES
    (101, 1, 'サイトA 公開講座のお知らせ（デモ）', '東京都サンプル区のデモ学園で公開講座を行います。', 'publish'),
    (102, 2, 'サイトB 行事予定（デモ）', '行事予定のサンプルです。', 'publish'),
    (103, 1, 'サイトA 研究室の新着情報（デモ）', '新着情報のサンプルです。', 'publish'),
    (104, 3, 'サイトC 園だより（デモ）', '園だよりのサンプルです。', 'publish'),
    (105, 2, '【下書き】未公開の行事変更案', '公開前の下書きです。', 'draft'),
    (106, 1, '【非公開】担当者連絡先 090-0000-0031', '内部向けの非公開メモです。', 'private');

INSERT INTO cms_api_tokens (token, author_id, role) VALUES
    ('demo_editor_token_yamada', 1, 'editor'),
    ('demo_reader_token_suzuki', 3, 'subscriber');

INSERT INTO lab_internal_registry (entry_id, system_name, contact_name, contact_phone) VALUES
    (1, 'demo_student_portal', '佐藤 花子', '090-0000-0041'),
    (2, 'demo_mail_relay', '鈴木 一郎', '090-0000-0042');

-- 最小権限：既定の PUBLIC 権限を剥がし、必要なものだけ cms_app へ付与する
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO cms_app;

-- 読み取りは公開記事・認証トークンのみ（同居台帳 lab_internal_registry および未使用の cms_authors は付与しない）
GRANT SELECT ON cms_posts, cms_api_tokens TO cms_app;
-- 監査記録は追記のみ（既存行の変更・削除・読み取りは与えない）
GRANT INSERT ON cms_security_events TO cms_app;
GRANT USAGE ON SEQUENCE cms_security_events_event_id_seq TO cms_app;
