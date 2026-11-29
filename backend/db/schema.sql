-- Idempotent. Applied by scripts/ingest.py, or paste into Supabase SQL editor.
create extension if not exists vector;

create table if not exists chunks (
    chunk_id  text primary key,
    doc       text not null,
    heading   text not null,
    text      text not null,
    tiers     text[] not null,
    embedding vector(768) not null
);

create index if not exists chunks_embedding_hnsw
    on chunks using hnsw (embedding vector_cosine_ops);

-- Block Supabase's public REST API from reading this table. The backend connects
-- as the postgres role, which bypasses RLS.
alter table chunks enable row level security;

-- Support Desk demo state: one JSON snapshot per visitor company, chat session and transcript
-- (app/desk/persistence.py), so a demo survives the free server sleeping.
create table if not exists desk_snapshots (
    kind         text not null,        -- workspace | session | transcript
    key          text not null,        -- workspace id or session id
    workspace_id text not null,
    data         jsonb not null,
    updated_at   timestamptz not null default now(),
    primary key (kind, key)
);

create index if not exists desk_snapshots_workspace on desk_snapshots (workspace_id);

alter table desk_snapshots enable row level security;
