-- Store rolling conversation summaries after each ten assistant replies.
-- Rollback: ALTER TABLE chat_sessions DROP COLUMN IF EXISTS summary_message_count;
-- Rollback: ALTER TABLE chat_sessions DROP COLUMN IF EXISTS conversation_summary;
ALTER TABLE chat_sessions
    ADD COLUMN IF NOT EXISTS conversation_summary TEXT,
    ADD COLUMN IF NOT EXISTS summary_message_count INTEGER NOT NULL DEFAULT 0;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'ck_chat_sessions_summary_message_count_nonnegative'
          AND conrelid = 'chat_sessions'::regclass
    ) THEN
        ALTER TABLE chat_sessions
            ADD CONSTRAINT ck_chat_sessions_summary_message_count_nonnegative
            CHECK (summary_message_count >= 0);
    END IF;
END;
$$;
