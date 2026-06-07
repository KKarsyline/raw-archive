-- ============================================================
-- Raw Archive — SQLite schema
--
-- Three tables: the main index, FTS5 trigram virtual table,
-- and a compact debug log.
--
-- All CREATE statements use IF NOT EXISTS so init can run
-- repeatedly without error.
-- ============================================================

-- Recommended: WAL mode for concurrent read/write stability
-- PRAGMA journal_mode = WAL;

-- ------------------------------------------------------------
-- Raw Archive index
-- Stores one row per indexed user/assistant message.
-- Only compact searchable text goes here — no attachments,
-- system prompts, tool traces, or full model payloads.
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw_archive_index (
  message_id      TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL,
  channel_id      TEXT,
  role            TEXT NOT NULL,        -- 'user' or 'assistant'
  indexed_text    TEXT NOT NULL,        -- searchable text body
  timestamp       TEXT NOT NULL,        -- message creation time (ISO 8601)
  r2_path         TEXT,                 -- reserved: cold archive pointer (S3/R2)
  created_at      TEXT NOT NULL         -- index entry creation time
);

CREATE INDEX IF NOT EXISTS idx_raw_archive_conv
  ON raw_archive_index(conversation_id, timestamp);

-- ------------------------------------------------------------
-- FTS5 trigram index
-- Trigram tokenizer handles CJK and mixed-language text well.
-- Index size is controlled by max_indexed_chars in config.
-- ------------------------------------------------------------
CREATE VIRTUAL TABLE IF NOT EXISTS raw_archive_fts USING fts5(
  indexed_text,
  content=raw_archive_index,
  content_rowid=rowid,
  tokenize='trigram'
);

-- ------------------------------------------------------------
-- Debug log (compact trace only)
-- Lazy cleanup: rows older than retain_days are deleted on write.
-- Does NOT store: full archived text, injected context blocks,
-- full model prompts, persona/system/summary content.
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw_archive_debug_log (
  id              TEXT PRIMARY KEY,
  conversation_id TEXT,
  message_id      TEXT,
  prompt_version  TEXT,
  route           TEXT NOT NULL DEFAULT 'none',
  triggered       INTEGER NOT NULL DEFAULT 0,
  injected        INTEGER NOT NULL DEFAULT 0,
  skip_reason     TEXT,
  trigger_type    TEXT,
  trigger_reason  TEXT,
  query           TEXT,
  candidate_count INTEGER NOT NULL DEFAULT 0,
  kept_count      INTEGER NOT NULL DEFAULT 0,
  hits            JSON,
  context_chars   INTEGER NOT NULL DEFAULT 0,
  created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_raw_archive_debug_created
  ON raw_archive_debug_log(created_at);

CREATE INDEX IF NOT EXISTS idx_raw_archive_debug_conv
  ON raw_archive_debug_log(conversation_id, created_at);
