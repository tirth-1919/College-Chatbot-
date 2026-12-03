-- Archive signed-in student sessions after 90 days without a message.
-- Archived sessions remain recoverable until the user explicitly deletes them.
-- Rollback: DROP INDEX IF EXISTS idx_chat_sessions_user_archive_activity;
-- Rollback: ALTER TABLE chat_sessions DROP COLUMN IF EXISTS archived_at;
ALTER TABLE chat_sessions
    ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ NULL;

CREATE INDEX IF NOT EXISTS idx_chat_sessions_user_archive_activity
    ON chat_sessions (user_id, college_id, archived_at, updated_at DESC)
    WHERE is_active = TRUE;
