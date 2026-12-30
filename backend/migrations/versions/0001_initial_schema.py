"""initial schema with 38 RLS-protected tenant tables and task claim functions

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-29 16:40:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CORE_SCHEMA_SQL = """
-- =============================================================================
-- 0. 辅助函数（vector / pg_trgm 扩展在 db 初始化阶段创建；若当前角色有权限则补建）
-- =============================================================================
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
        CREATE EXTENSION vector;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm')
       AND EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm') THEN
        CREATE EXTENSION pg_trgm;
    END IF;
END $$;

CREATE FUNCTION app_current_user() RETURNS uuid
LANGUAGE sql STABLE AS
$$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$;

-- =============================================================================
-- 1. 身份、会话、实例状态（无 RLS，仅 identity 模块访问）
-- =============================================================================
CREATE TABLE users (
    id                uuid PRIMARY KEY,
    username          text NOT NULL,
    password_hash     text NOT NULL,
    role              text NOT NULL DEFAULT 'user' CHECK (role IN ('admin','user')),
    is_active         boolean NOT NULL DEFAULT true,
    session_epoch     integer NOT NULL DEFAULT 0,
    storage_dir_name  text NOT NULL UNIQUE,
    preferences_json  jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_users_username ON users (lower(username));

CREATE TABLE auth_sessions (
    id            uuid PRIMARY KEY,
    user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_sha256  bytea NOT NULL UNIQUE,
    csrf_secret   bytea NOT NULL,
    epoch         integer NOT NULL,
    user_agent    text,
    expires_at    timestamptz NOT NULL,
    revoked_at    timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_auth_sessions_user ON auth_sessions (user_id);

CREATE TABLE instance_state (
    key         text PRIMARY KEY,
    value_json  jsonb NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- =============================================================================
-- 2. 模型配置与向量空间（ACC-002）
-- =============================================================================
CREATE TABLE embedding_spaces (
    id                    uuid PRIMARY KEY,
    user_id               uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider_fingerprint  text NOT NULL,
    model_name            text NOT NULL,
    dim                   integer NOT NULL CHECK (dim BETWEEN 8 AND 8192),
    is_normalized         boolean NOT NULL DEFAULT true,
    retired_at            timestamptz,
    created_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    UNIQUE (user_id, provider_fingerprint, dim)
);

CREATE TABLE model_configs (
    id                  uuid PRIMARY KEY,
    user_id             uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slot                text NOT NULL CHECK (slot IN ('fast_llm','reasoning_llm','embedding','reranker','parser_mineru','parser_paddle')),
    source              text NOT NULL DEFAULT 'user' CHECK (source IN ('user','instance_template')),
    base_url            text,
    model_name          text,
    api_key_ciphertext  bytea,
    api_key_hint        text,
    extra_params_json   jsonb NOT NULL DEFAULT '{}'::jsonb,
    embedding_space_id  uuid,
    is_enabled          boolean NOT NULL DEFAULT true,
    last_test_at        timestamptz,
    last_test_ok        boolean,
    revision            bigint NOT NULL DEFAULT 1,
    updated_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, slot),
    FOREIGN KEY (user_id, embedding_space_id) REFERENCES embedding_spaces(user_id, id),
    CHECK (source = 'instance_template' OR (base_url IS NOT NULL AND model_name IS NOT NULL))
);

-- =============================================================================
-- 3. 文献与组织（LIB-001 ~ LIB-003）
-- =============================================================================
CREATE TABLE documents (
    id                    uuid PRIMARY KEY,
    user_id               uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    storage_slug          text NOT NULL,
    source_type           text NOT NULL CHECK (source_type IN ('upload','arxiv')),
    file_sha256           bytea,
    pdf_rel_path          text,
    file_size_bytes       bigint,
    page_count            integer,
    arxiv_id              text,
    doi                   text,
    citation_key          text NOT NULL,
    doc_type              text NOT NULL DEFAULT 'paper' CHECK (doc_type IN ('paper','preprint','survey','thesis','book_chapter','other')),
    title                 text NOT NULL,
    title_zh              text,
    authors_json          jsonb NOT NULL DEFAULT '[]'::jsonb,
    year                  integer CHECK (year IS NULL OR year BETWEEN 1900 AND 2100),
    venue                 text,
    ccf_rank              text,
    abstract              text,
    ai_brief_zh           text,
    quick_note            text,
    links_json            jsonb NOT NULL DEFAULT '[]'::jsonb,
    user_edited_fields    text[] NOT NULL DEFAULT '{}',
    read_status           text NOT NULL DEFAULT 'unread' CHECK (read_status IN ('unread','to_read','reading','read')),
    is_starred            boolean NOT NULL DEFAULT false,
    last_read_state_json  jsonb NOT NULL DEFAULT '{}'::jsonb,
    last_opened_at        timestamptz,
    is_archived           boolean NOT NULL DEFAULT false,
    trashed_at            timestamptz,
    lifecycle             text NOT NULL DEFAULT 'active' CHECK (lifecycle IN ('active','purging')),
    active_revision_id    uuid,
    file_status           text NOT NULL DEFAULT 'pending' CHECK (file_status IN ('pending','file_saved','download_failed','corrupt')),
    parse_status          text NOT NULL DEFAULT 'pending' CHECK (parse_status IN ('pending','running','ready','degraded','failed')),
    bm25_status           text NOT NULL DEFAULT 'pending' CHECK (bm25_status IN ('pending','running','ready','failed')),
    vector_status         text NOT NULL DEFAULT 'idle' CHECK (vector_status IN ('idle','pending','running','ready','stale','failed')),
    summary_status        text NOT NULL DEFAULT 'idle' CHECK (summary_status IN ('idle','pending','running','ready','failed')),
    translation_status    text NOT NULL DEFAULT 'idle' CHECK (translation_status IN ('idle','running','ready','partial','failed','stale')),
    status_detail_json    jsonb NOT NULL DEFAULT '{}'::jsonb,
    revision              bigint NOT NULL DEFAULT 1,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    UNIQUE (user_id, citation_key),
    UNIQUE (user_id, storage_slug),
    CHECK ((file_sha256 IS NULL) = (pdf_rel_path IS NULL))
);
CREATE UNIQUE INDEX uq_documents_user_sha ON documents (user_id, file_sha256) WHERE file_sha256 IS NOT NULL;
CREATE UNIQUE INDEX uq_documents_user_arxiv ON documents (user_id, arxiv_id) WHERE arxiv_id IS NOT NULL;
CREATE INDEX idx_documents_list ON documents (user_id, trashed_at, is_archived, updated_at DESC);

CREATE TABLE import_items (
    id             uuid PRIMARY KEY,
    user_id        uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    batch_id       uuid NOT NULL,
    request_key    text NOT NULL,
    source_kind    text NOT NULL CHECK (source_kind IN ('upload','arxiv')),
    source_ref     text NOT NULL,
    doc_id         uuid,
    outcome        text NOT NULL CHECK (outcome IN ('created','duplicate','pending_download','failed')),
    error_code     text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, request_key),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE SET NULL (doc_id)
);

CREATE TABLE folders (
    id          uuid PRIMARY KEY,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    parent_id   uuid,
    name        text NOT NULL,
    sort_order  integer NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    UNIQUE NULLS NOT DISTINCT (user_id, parent_id, name),
    FOREIGN KEY (user_id, parent_id) REFERENCES folders(user_id, id) ON DELETE RESTRICT,
    CHECK (parent_id IS NULL OR parent_id <> id)
);

CREATE TABLE document_folders (
    user_id     uuid NOT NULL,
    doc_id      uuid NOT NULL,
    folder_id   uuid NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, folder_id, doc_id),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, folder_id) REFERENCES folders(user_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_document_folders_doc ON document_folders (user_id, doc_id);

CREATE TABLE tags (
    id          uuid PRIMARY KEY,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        text NOT NULL,
    color       text NOT NULL DEFAULT 'slate',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id)
);
CREATE UNIQUE INDEX uq_tags_name ON tags (user_id, lower(name));

CREATE TABLE document_tags (
    user_id  uuid NOT NULL,
    doc_id   uuid NOT NULL,
    tag_id   uuid NOT NULL,
    PRIMARY KEY (user_id, tag_id, doc_id),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, tag_id) REFERENCES tags(user_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_document_tags_doc ON document_tags (user_id, doc_id);

CREATE TABLE projects (
    id               uuid PRIMARY KEY,
    user_id          uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    storage_slug     text NOT NULL,
    name             text NOT NULL,
    instructions_md  text NOT NULL DEFAULT '',
    is_archived      boolean NOT NULL DEFAULT false,
    revision         bigint NOT NULL DEFAULT 1,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    UNIQUE (user_id, storage_slug)
);

CREATE TABLE project_documents (
    user_id        uuid NOT NULL,
    project_id     uuid NOT NULL,
    doc_id         uuid NOT NULL,
    citation_role  text NOT NULL DEFAULT 'research_material' CHECK (citation_role IN ('research_material','formal_citation')),
    added_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, project_id, doc_id),
    FOREIGN KEY (user_id, project_id) REFERENCES projects(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_project_documents_doc ON project_documents (user_id, doc_id);

-- =============================================================================
-- 4. 解析版本、页、结构化块（DOC-001，I3）
-- =============================================================================
CREATE TABLE pdf_pages (
    user_id        uuid NOT NULL,
    doc_id         uuid NOT NULL,
    page_no        integer NOT NULL CHECK (page_no >= 1),
    width_pt       real NOT NULL,
    height_pt      real NOT NULL,
    rotation       smallint NOT NULL DEFAULT 0 CHECK (rotation IN (0,90,180,270)),
    cropbox_json   jsonb NOT NULL,
    has_text_layer boolean NOT NULL,
    PRIMARY KEY (user_id, doc_id, page_no),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE
);

CREATE TABLE parse_revisions (
    id               uuid PRIMARY KEY,
    user_id          uuid NOT NULL,
    doc_id           uuid NOT NULL,
    channel          text NOT NULL CHECK (channel IN ('l0_pymupdf','l1_mineru_vlm','l1_paddle_vl')),
    provider_model   text,
    adapter_version  text NOT NULL,
    pdf_sha256       bytea NOT NULL,
    status           text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','running','succeeded','failed','rejected')),
    remote_job_id    text,
    quality_json     jsonb NOT NULL DEFAULT '{}'::jsonb,
    page_count       integer,
    block_count      integer,
    error_code       text,
    requested_by     text NOT NULL DEFAULT 'auto' CHECK (requested_by IN ('auto','user','failover','eval')),
    created_at       timestamptz NOT NULL DEFAULT now(),
    finished_at      timestamptz,
    UNIQUE (user_id, id),
    UNIQUE (user_id, doc_id, id),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_parse_revisions_doc ON parse_revisions (user_id, doc_id, created_at DESC);

ALTER TABLE documents ADD CONSTRAINT fk_documents_active_revision
    FOREIGN KEY (user_id, id, active_revision_id) REFERENCES parse_revisions(user_id, doc_id, id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE document_blocks (
    id                     uuid PRIMARY KEY,
    user_id                uuid NOT NULL,
    doc_id                 uuid NOT NULL,
    revision_id            uuid NOT NULL,
    page_no                integer NOT NULL CHECK (page_no >= 1),
    order_index            integer NOT NULL CHECK (order_index >= 0),
    block_type             text NOT NULL CHECK (block_type IN ('heading','paragraph','list','math','figure','table','caption','code','reference','fallback')),
    heading_level          smallint CHECK (heading_level IS NULL OR heading_level BETWEEN 1 AND 6),
    bbox_json              jsonb NOT NULL,
    section_path           text,
    text_en                text NOT NULL DEFAULT '',
    source_lang            text NOT NULL DEFAULT 'en',
    latex                  text,
    table_html             text,
    region_image_rel_path  text,
    continuation_group     integer,
    content_sha256         bytea NOT NULL,
    quality                text NOT NULL DEFAULT 'ok' CHECK (quality IN ('ok','low','fallback')),
    UNIQUE (user_id, id),
    UNIQUE (user_id, doc_id, revision_id, id),
    UNIQUE (revision_id, order_index),
    FOREIGN KEY (user_id, doc_id, revision_id) REFERENCES parse_revisions(user_id, doc_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_blocks_page ON document_blocks (user_id, revision_id, page_no);

-- =============================================================================
-- 5. 分块、BM25 词频、向量（RAG-001）
-- =============================================================================
CREATE TABLE chunk_sets (
    id                uuid PRIMARY KEY,
    user_id           uuid NOT NULL,
    doc_id            uuid NOT NULL,
    revision_id       uuid NOT NULL,
    config_hash       text NOT NULL,
    config_json       jsonb NOT NULL,
    tokenizer_id      text NOT NULL DEFAULT 'tiktoken:cl100k_base',
    analyzer_version  text NOT NULL DEFAULT 'bilingual-v1',
    is_online         boolean NOT NULL DEFAULT false,
    status            text NOT NULL DEFAULT 'building' CHECK (status IN ('building','ready','failed')),
    chunk_count       integer,
    created_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    UNIQUE (revision_id, config_hash),
    FOREIGN KEY (user_id, doc_id, revision_id) REFERENCES parse_revisions(user_id, doc_id, id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX uq_chunk_sets_online ON chunk_sets (revision_id) WHERE is_online;

CREATE TABLE chunks (
    id              uuid PRIMARY KEY,
    user_id         uuid NOT NULL,
    doc_id          uuid NOT NULL,
    chunk_set_id    uuid NOT NULL,
    ordinal         integer NOT NULL CHECK (ordinal >= 0),
    page_start      integer NOT NULL,
    page_end        integer NOT NULL CHECK (page_end >= page_start),
    section_path    text,
    content         text NOT NULL,
    token_count     integer NOT NULL,
    content_sha256  bytea NOT NULL,
    lex_terms       jsonb NOT NULL,
    lex_len         integer NOT NULL,
    UNIQUE (user_id, id),
    UNIQUE (chunk_set_id, ordinal),
    FOREIGN KEY (user_id, chunk_set_id) REFERENCES chunk_sets(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_chunks_set ON chunks (user_id, chunk_set_id, ordinal);

CREATE TABLE chunk_blocks (
    user_id            uuid NOT NULL,
    chunk_id           uuid NOT NULL,
    seq                smallint NOT NULL,
    block_id           uuid NOT NULL,
    block_char_start   integer NOT NULL,
    block_char_end     integer NOT NULL CHECK (block_char_end >= block_char_start),
    PRIMARY KEY (user_id, chunk_id, seq),
    FOREIGN KEY (user_id, chunk_id) REFERENCES chunks(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, block_id) REFERENCES document_blocks(user_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_chunk_blocks_block ON chunk_blocks (user_id, block_id);

CREATE TABLE chunk_embeddings (
    user_id     uuid NOT NULL,
    chunk_id    uuid NOT NULL,
    space_id    uuid NOT NULL,
    dim         integer NOT NULL,
    embedding   vector NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, chunk_id, space_id),
    CHECK (vector_dims(embedding) = dim),
    FOREIGN KEY (user_id, chunk_id) REFERENCES chunks(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, space_id) REFERENCES embedding_spaces(user_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_chunk_embeddings_space ON chunk_embeddings (user_id, space_id);

CREATE TABLE document_embeddings (
    user_id       uuid NOT NULL,
    doc_id        uuid NOT NULL,
    space_id      uuid NOT NULL,
    dim           integer NOT NULL,
    source_sha256 bytea NOT NULL,
    embedding     vector NOT NULL,
    PRIMARY KEY (user_id, doc_id, space_id),
    CHECK (vector_dims(embedding) = dim),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, space_id) REFERENCES embedding_spaces(user_id, id) ON DELETE CASCADE
);

-- =============================================================================
-- 6. 锚点、投影、批注（RDR-002 / ANN-001，I4）
-- =============================================================================
CREATE TABLE anchors (
    id                     uuid PRIMARY KEY,
    user_id                uuid NOT NULL,
    doc_id                 uuid NOT NULL,
    carrier                text NOT NULL CHECK (carrier IN ('structured_en','structured_zh','pdf_text','pdf_region')),
    origin_revision_id     uuid,
    origin_block_id        uuid,
    page_no                integer NOT NULL CHECK (page_no >= 1),
    bbox_list_json         jsonb NOT NULL,
    parts_json             jsonb NOT NULL DEFAULT '[]'::jsonb,
    start_offset           integer,
    end_offset             integer,
    text_quote             text NOT NULL DEFAULT '',
    prefix                 text NOT NULL DEFAULT '',
    suffix                 text NOT NULL DEFAULT '',
    zh_quote               text,
    region_image_rel_path  text,
    created_at             timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, doc_id, origin_revision_id) REFERENCES parse_revisions(user_id, doc_id, id),
    FOREIGN KEY (user_id, origin_block_id) REFERENCES document_blocks(user_id, id)
);
CREATE INDEX idx_anchors_doc ON anchors (user_id, doc_id, page_no);

CREATE TABLE anchor_projections (
    user_id           uuid NOT NULL,
    anchor_id         uuid NOT NULL,
    revision_id       uuid NOT NULL,
    part_no           smallint NOT NULL DEFAULT 0,
    block_id          uuid,
    start_offset      integer,
    end_offset        integer,
    precision         text NOT NULL CHECK (precision IN ('exact','block','page','unresolved')),
    score             real,
    resolver_version  text NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, anchor_id, revision_id, part_no),
    FOREIGN KEY (user_id, anchor_id) REFERENCES anchors(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, revision_id) REFERENCES parse_revisions(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, block_id) REFERENCES document_blocks(user_id, id) ON DELETE CASCADE
);

CREATE TABLE annotations (
    id          uuid PRIMARY KEY,
    user_id     uuid NOT NULL,
    doc_id      uuid NOT NULL,
    anchor_id   uuid NOT NULL,
    color       text NOT NULL DEFAULT 'amber',
    comment_md  text NOT NULL DEFAULT '',
    revision    bigint NOT NULL DEFAULT 1,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    UNIQUE (user_id, anchor_id),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, anchor_id) REFERENCES anchors(user_id, id)
);
CREATE INDEX idx_annotations_doc ON annotations (user_id, doc_id);

-- =============================================================================
-- 7. 速览、翻译（DOC-002 / TRN-001）
-- =============================================================================
CREATE TABLE ai_summaries (
    id                  uuid PRIMARY KEY,
    user_id             uuid NOT NULL,
    doc_id              uuid NOT NULL,
    template_key        text NOT NULL DEFAULT 'default_5',
    abstract_md         text NOT NULL DEFAULT '',
    keywords_json       jsonb NOT NULL DEFAULT '[]'::jsonb,
    contributions_md    text NOT NULL DEFAULT '',
    method_md           text NOT NULL DEFAULT '',
    experiments_md      text NOT NULL DEFAULT '',
    takeaways_md        text NOT NULL DEFAULT '',
    citations_json      jsonb NOT NULL DEFAULT '[]'::jsonb,
    source_revision_id  uuid,
    model_used          text,
    is_manually_edited  boolean NOT NULL DEFAULT false,
    revision            bigint NOT NULL DEFAULT 1,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, doc_id),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, doc_id, source_revision_id) REFERENCES parse_revisions(user_id, doc_id, id)
);

CREATE TABLE translation_artifacts (
    id                    uuid PRIMARY KEY,
    user_id               uuid NOT NULL,
    doc_id                uuid NOT NULL,
    revision_id           uuid NOT NULL,
    profile_hash          text NOT NULL,
    glossary_json         jsonb NOT NULL DEFAULT '{}'::jsonb,
    style_instructions    text,
    model_used            text,
    status                text NOT NULL DEFAULT 'running' CHECK (status IN ('running','ready','partial','failed','stale')),
    total_blocks          integer NOT NULL DEFAULT 0,
    done_blocks           integer NOT NULL DEFAULT 0,
    failed_blocks         integer NOT NULL DEFAULT 0,
    zh_md_rel_path        text,
    bilingual_md_rel_path text,
    html_rel_path         text,
    updated_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    UNIQUE (user_id, doc_id),
    FOREIGN KEY (user_id, doc_id, revision_id) REFERENCES parse_revisions(user_id, doc_id, id)
);

CREATE TABLE translated_blocks (
    user_id         uuid NOT NULL,
    artifact_id     uuid NOT NULL,
    block_id        uuid NOT NULL,
    source_sha256   bytea NOT NULL,
    text_zh         text,
    status          text NOT NULL CHECK (status IN ('ok','flagged','failed')),
    flags_json      jsonb NOT NULL DEFAULT '[]'::jsonb,
    PRIMARY KEY (user_id, artifact_id, block_id),
    FOREIGN KEY (user_id, artifact_id) REFERENCES translation_artifacts(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, block_id) REFERENCES document_blocks(user_id, id) ON DELETE CASCADE
);

-- =============================================================================
-- 8. Markdown 笔记与写入提案（NTE-001，I8）
-- =============================================================================
CREATE TABLE markdown_notes (
    id              uuid PRIMARY KEY,
    user_id         uuid NOT NULL,
    scope_type      text NOT NULL CHECK (scope_type IN ('document','project')),
    doc_id          uuid,
    project_id      uuid,
    title           text NOT NULL,
    file_rel_path   text NOT NULL,
    content_sha256  bytea NOT NULL,
    size_bytes      integer NOT NULL DEFAULT 0,
    search_text     text NOT NULL DEFAULT '',
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    UNIQUE (user_id, file_rel_path),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, project_id) REFERENCES projects(user_id, id) ON DELETE CASCADE,
    CONSTRAINT chk_note_owner CHECK (
        (scope_type = 'document' AND doc_id IS NOT NULL AND project_id IS NULL) OR
        (scope_type = 'project'  AND project_id IS NOT NULL AND doc_id IS NULL))
);

-- =============================================================================
-- 9. 会话、轮次、证据、引文（CHT-001/002, RAG-002, AGT-001，I5~I7）
-- =============================================================================
CREATE TABLE chat_sessions (
    id                     uuid PRIMARY KEY,
    user_id                uuid NOT NULL,
    is_ephemeral           boolean NOT NULL DEFAULT false,
    ephemeral_lease_until  timestamptz,
    scope_type             text NOT NULL CHECK (scope_type IN ('document','project','library')),
    doc_id                 uuid,
    project_id             uuid,
    origin_anchor_id       uuid,
    title                  text NOT NULL DEFAULT '新对话',
    title_is_auto          boolean NOT NULL DEFAULT true,
    model_slot             text NOT NULL DEFAULT 'reasoning_llm' CHECK (model_slot IN ('fast_llm','reasoning_llm')),
    work_depth             text NOT NULL DEFAULT 'auto' CHECK (work_depth IN ('auto','fast','deep')),
    revision               bigint NOT NULL DEFAULT 1,
    created_at             timestamptz NOT NULL DEFAULT now(),
    updated_at             timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE SET NULL (doc_id),
    FOREIGN KEY (user_id, project_id) REFERENCES projects(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, origin_anchor_id) REFERENCES anchors(user_id, id) ON DELETE SET NULL (origin_anchor_id),
    CHECK (is_ephemeral = (ephemeral_lease_until IS NOT NULL)),
    CHECK ((scope_type = 'library' AND doc_id IS NULL AND project_id IS NULL)
        OR (scope_type = 'document' AND project_id IS NULL)
        OR (scope_type = 'project' AND project_id IS NOT NULL))
);
CREATE INDEX idx_sessions_list ON chat_sessions (user_id, is_ephemeral, updated_at DESC);

CREATE TABLE chat_turns (
    id                      uuid PRIMARY KEY,
    user_id                 uuid NOT NULL,
    session_id              uuid NOT NULL,
    seq                     integer NOT NULL,
    status                  text NOT NULL DEFAULT 'running' CHECK (status IN ('running','completed','stopped','failed')),
    answer_mode             text NOT NULL CHECK (answer_mode IN ('agent','fixed_rag','none')),
    work_depth              text NOT NULL,
    model_slot              text NOT NULL,
    model_used              text,
    retrieval_mode_actual   text CHECK (retrieval_mode_actual IN ('hybrid','bm25_only','vector_only','none')),
    allowed_doc_ids         uuid[] NOT NULL,
    scope_hash              bytea NOT NULL,
    library_recommend_grant boolean NOT NULL DEFAULT false,
    viewport_json           jsonb,
    honesty_flags_json      jsonb NOT NULL DEFAULT '{}'::jsonb,
    usage_json              jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at              timestamptz NOT NULL DEFAULT now(),
    finished_at             timestamptz,
    UNIQUE (user_id, id),
    UNIQUE (session_id, seq),
    FOREIGN KEY (user_id, session_id) REFERENCES chat_sessions(user_id, id) ON DELETE CASCADE
);

CREATE TABLE turn_documents (
    user_id       uuid NOT NULL,
    turn_id       uuid NOT NULL,
    doc_id        uuid NOT NULL,
    revision_id   uuid,
    chunk_set_id  uuid,
    space_id      uuid,
    PRIMARY KEY (user_id, turn_id, doc_id),
    FOREIGN KEY (user_id, turn_id) REFERENCES chat_turns(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE
);

CREATE TABLE chat_messages (
    id          uuid PRIMARY KEY,
    user_id     uuid NOT NULL,
    session_id  uuid NOT NULL,
    turn_id     uuid NOT NULL,
    seq         integer NOT NULL,
    role        text NOT NULL CHECK (role IN ('user','assistant')),
    content_md  text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    UNIQUE (session_id, seq),
    FOREIGN KEY (user_id, session_id) REFERENCES chat_sessions(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, turn_id) REFERENCES chat_turns(user_id, id) ON DELETE CASCADE
);

CREATE TABLE message_anchors (
    user_id     uuid NOT NULL,
    message_id  uuid NOT NULL,
    seq         smallint NOT NULL,
    anchor_id   uuid NOT NULL,
    PRIMARY KEY (user_id, message_id, seq),
    FOREIGN KEY (user_id, message_id) REFERENCES chat_messages(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, anchor_id) REFERENCES anchors(user_id, id)
);

CREATE TABLE tool_events (
    user_id            uuid NOT NULL,
    turn_id            uuid NOT NULL,
    seq                smallint NOT NULL,
    tool_name          text NOT NULL,
    args_json          jsonb NOT NULL,
    result_digest_json jsonb NOT NULL,
    source_doc_ids     uuid[] NOT NULL DEFAULT '{}',
    status             text NOT NULL CHECK (status IN ('ok','denied','error')),
    duration_ms        integer,
    PRIMARY KEY (user_id, turn_id, seq),
    FOREIGN KEY (user_id, turn_id) REFERENCES chat_turns(user_id, id) ON DELETE CASCADE
);

CREATE TABLE turn_evidence (
    user_id       uuid NOT NULL,
    turn_id       uuid NOT NULL,
    ref_number    integer NOT NULL CHECK (ref_number >= 1),
    source_kind   text NOT NULL CHECK (source_kind IN ('paper_block','user_note','annotation')),
    doc_id        uuid,
    revision_id   uuid,
    block_id      uuid,
    note_id       uuid,
    annotation_id uuid,
    page_no       integer,
    bbox_json     jsonb,
    snippet       text NOT NULL,
    source_tool   text NOT NULL,
    rank_json     jsonb NOT NULL DEFAULT '{}'::jsonb,
    sent_to_model boolean NOT NULL DEFAULT true,
    PRIMARY KEY (user_id, turn_id, ref_number),
    FOREIGN KEY (user_id, turn_id) REFERENCES chat_turns(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, turn_id, doc_id) REFERENCES turn_documents(user_id, turn_id, doc_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, block_id) REFERENCES document_blocks(user_id, id) ON DELETE CASCADE,
    CHECK ((source_kind = 'paper_block') = (block_id IS NOT NULL))
);
CREATE UNIQUE INDEX uq_turn_evidence_block ON turn_evidence (user_id, turn_id, block_id) WHERE block_id IS NOT NULL;

CREATE TABLE citations (
    id           uuid PRIMARY KEY,
    user_id      uuid NOT NULL,
    message_id   uuid NOT NULL,
    turn_id      uuid NOT NULL,
    ref_number   integer NOT NULL,
    status       text NOT NULL CHECK (status IN ('valid','invalid')),
    anchor_id    uuid,
    UNIQUE (user_id, message_id, ref_number),
    FOREIGN KEY (user_id, message_id) REFERENCES chat_messages(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, anchor_id) REFERENCES anchors(user_id, id)
);

CREATE TABLE note_proposals (
    id                     uuid PRIMARY KEY,
    user_id                uuid NOT NULL,
    turn_id                uuid NOT NULL,
    target_note_id         uuid,
    scope_type             text NOT NULL CHECK (scope_type IN ('document','project')),
    doc_id                 uuid,
    project_id             uuid,
    write_mode             text NOT NULL CHECK (write_mode IN ('create_new','append')),
    proposed_title         text NOT NULL,
    draft_md               text NOT NULL,
    status                 text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','applying','applied','rejected','expired')),
    expected_result_sha256 bytea,
    expires_at             timestamptz NOT NULL,
    resolved_at            timestamptz,
    created_at             timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    FOREIGN KEY (user_id, turn_id) REFERENCES chat_turns(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, target_note_id) REFERENCES markdown_notes(user_id, id) ON DELETE CASCADE
);

CREATE TABLE query_expansions (
    user_id           uuid NOT NULL,
    query_sha256      bytea NOT NULL,
    model_fingerprint text NOT NULL,
    prompt_version    text NOT NULL,
    terms_json        jsonb NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, query_sha256, model_fingerprint, prompt_version)
);

-- =============================================================================
-- 10. 后台任务（OPS-001）
-- =============================================================================
CREATE TABLE background_tasks (
    id              uuid PRIMARY KEY,
    user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind            text NOT NULL CHECK (kind IN (
                       'arxiv_fetch','parse_l0','parse_l1','publish_revision','build_chunks',
                       'embed_chunks','embed_document','generate_summary','generate_brief',
                       'translate_full','purge_document','gc')),
    doc_id          uuid,
    target_json     jsonb NOT NULL DEFAULT '{}'::jsonb,
    dedupe_key      text NOT NULL,
    status          text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','retry_wait','succeeded','failed','blocked','cancelled','superseded')),
    priority        smallint NOT NULL DEFAULT 100,
    run_after       timestamptz NOT NULL DEFAULT now(),
    attempt         smallint NOT NULL DEFAULT 0,
    max_attempts    smallint NOT NULL DEFAULT 4,
    lease_until     timestamptz,
    fence           bigint NOT NULL DEFAULT 0,
    worker_id       text,
    checkpoint_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    progress_pct    smallint NOT NULL DEFAULT 0 CHECK (progress_pct BETWEEN 0 AND 100),
    error_code      text,
    error_safe_msg  text,
    parent_task_id  uuid,
    created_at      timestamptz NOT NULL DEFAULT now(),
    started_at      timestamptz,
    finished_at     timestamptz,
    UNIQUE (user_id, dedupe_key),
    FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_tasks_claim ON background_tasks (status, priority, run_after) WHERE status IN ('queued','retry_wait');
CREATE INDEX idx_tasks_lease ON background_tasks (lease_until) WHERE status = 'running';
CREATE INDEX idx_tasks_user_doc ON background_tasks (user_id, doc_id, created_at DESC);

-- =============================================================================
-- 11. 评测快照（EXP-001）
-- =============================================================================
CREATE TABLE eval_snapshots (
    id               uuid PRIMARY KEY,
    user_id          uuid NOT NULL REFERENCES users(id),
    name             text NOT NULL,
    manifest_json    jsonb NOT NULL,
    manifest_sha256  bytea NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, id),
    UNIQUE (user_id, name)
);

CREATE TABLE eval_snapshot_members (
    user_id       uuid NOT NULL,
    snapshot_id   uuid NOT NULL,
    doc_id        uuid NOT NULL,
    revision_id   uuid NOT NULL,
    PRIMARY KEY (user_id, snapshot_id, doc_id),
    FOREIGN KEY (user_id, snapshot_id) REFERENCES eval_snapshots(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, doc_id, revision_id) REFERENCES parse_revisions(user_id, doc_id, id)
);

-- =============================================================================
-- 12. pg_trgm 索引（pg17 必然存在；无 contrib 的本地嵌入测试环境跳过并告警）
-- =============================================================================
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm') THEN
        CREATE INDEX idx_documents_title_trgm ON documents USING gin (title gin_trgm_ops);
        CREATE INDEX idx_annotations_comment_trgm ON annotations USING gin (comment_md gin_trgm_ops);
        CREATE INDEX idx_notes_search_trgm ON markdown_notes USING gin (search_text gin_trgm_ops);
        CREATE INDEX idx_messages_content_trgm ON chat_messages USING gin (content_md gin_trgm_ops);
    ELSE
        RAISE WARNING 'pg_trgm extension not installed; skipping GIN trigram indexes';
    END IF;
END $$;

-- =============================================================================
-- 13. 行级安全（38 张业务表全部启用并强制）
-- =============================================================================
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'embedding_spaces','model_configs','documents','import_items','folders','document_folders',
    'tags','document_tags','projects','project_documents','pdf_pages','parse_revisions',
    'document_blocks','chunk_sets','chunks','chunk_blocks','chunk_embeddings','document_embeddings',
    'anchors','anchor_projections','annotations','ai_summaries','translation_artifacts',
    'translated_blocks','markdown_notes','chat_sessions','chat_turns','turn_documents',
    'chat_messages','message_anchors','tool_events','turn_evidence','citations','note_proposals',
    'query_expansions','background_tasks','eval_snapshots','eval_snapshot_members']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (user_id = app_current_user()) WITH CHECK (user_id = app_current_user())', t);
  END LOOP;
END $$;

-- =============================================================================
-- 14. 跨租户调度与运维聚合函数（由 paperreed_ops NOLOGIN BYPASSRLS 角色持有）
-- =============================================================================
CREATE FUNCTION claim_tasks(p_worker text, p_kinds text[], p_limit int)
RETURNS TABLE (task_id uuid, user_id uuid, fence bigint)
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  UPDATE background_tasks t
     SET status = 'running', attempt = t.attempt + 1, fence = t.fence + 1,
         worker_id = p_worker, lease_until = now() + interval '90 seconds',
         started_at = coalesce(t.started_at, now())
   WHERE t.id IN (
         SELECT id FROM background_tasks
          WHERE status IN ('queued','retry_wait') AND run_after <= now() AND kind = ANY(p_kinds)
          ORDER BY priority, run_after, id
          FOR UPDATE SKIP LOCKED
          LIMIT p_limit)
  RETURNING t.id, t.user_id, t.fence
$$;

CREATE FUNCTION recover_expired_leases() RETURNS integer
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  WITH recovered AS (
    UPDATE background_tasks
       SET status = CASE WHEN attempt >= max_attempts THEN 'failed' ELSE 'retry_wait' END,
           lease_until = NULL,
           run_after = now() + interval '5 seconds',
           error_code = CASE WHEN attempt >= max_attempts THEN 'LEASE_EXPIRED' ELSE error_code END
     WHERE status = 'running' AND lease_until < now()
    RETURNING 1
  )
  SELECT count(*)::integer FROM recovered
$$;

CREATE FUNCTION ops_task_stats()
RETURNS TABLE (kind text, status text, task_count bigint, oldest_queued_sec double precision)
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  SELECT kind, status, count(*)::bigint,
         extract(epoch FROM (now() - min(created_at) FILTER (WHERE status IN ('queued','retry_wait'))))::double precision
    FROM background_tasks
   GROUP BY kind, status
$$;

-- 若 paperreed_ops / paperreed_app 角色已由 db init 创建，则自动移交函数属主并授予最小权限
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_ops') THEN
        ALTER FUNCTION claim_tasks(text, text[], int) OWNER TO paperreed_ops;
        ALTER FUNCTION recover_expired_leases() OWNER TO paperreed_ops;
        ALTER FUNCTION ops_task_stats() OWNER TO paperreed_ops;
        GRANT SELECT, UPDATE ON background_tasks TO paperreed_ops;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO paperreed_app;
        GRANT EXECUTE ON FUNCTION app_current_user() TO paperreed_app;
        GRANT EXECUTE ON FUNCTION claim_tasks(text, text[], int) TO paperreed_app;
        GRANT EXECUTE ON FUNCTION recover_expired_leases() TO paperreed_app;
        GRANT EXECUTE ON FUNCTION ops_task_stats() TO paperreed_app;
    END IF;
END $$;
"""


def upgrade() -> None:
    op.execute(_CORE_SCHEMA_SQL)


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS ops_task_stats();
        DROP FUNCTION IF EXISTS recover_expired_leases();
        DROP FUNCTION IF EXISTS claim_tasks(text, text[], int);
        DROP TABLE IF EXISTS eval_snapshot_members, eval_snapshots, background_tasks,
            query_expansions, note_proposals, citations, turn_evidence, tool_events,
            message_anchors, chat_messages, turn_documents, chat_turns, chat_sessions,
            markdown_notes, translated_blocks, translation_artifacts, ai_summaries,
            annotations, anchor_projections, anchors, document_embeddings, chunk_embeddings,
            chunk_blocks, chunks, chunk_sets, document_blocks, parse_revisions, pdf_pages,
            project_documents, projects, document_tags, tags, document_folders, folders,
            import_items, documents, model_configs, embedding_spaces, instance_state,
            auth_sessions, users CASCADE;
        DROP FUNCTION IF EXISTS app_current_user();
        """
    )
