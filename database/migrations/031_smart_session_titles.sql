-- Adds a marker so automated naming never overwrites a student's explicit title.
-- Rollback: ALTER TABLE chat_sessions DROP COLUMN IF EXISTS session_title_customized;
ALTER TABLE chat_sessions
    ADD COLUMN IF NOT EXISTS session_title_customized BOOLEAN NOT NULL DEFAULT FALSE;
