-- Rollback: DROP TABLE IF EXISTS unanswered_question_occurrences;
CREATE TABLE IF NOT EXISTS unanswered_question_occurrences (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    college_id UUID NOT NULL REFERENCES colleges(id) ON DELETE CASCADE,
    session_id UUID REFERENCES chat_sessions(id) ON DELETE SET NULL,
    message_id UUID REFERENCES chat_messages(id) ON DELETE SET NULL,
    question_key VARCHAR(64) NOT NULL,
    question_text TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_unanswered_occurrence_message UNIQUE (message_id)
);

CREATE INDEX IF NOT EXISTS ix_unanswered_occurrences_tenant_key_time
    ON unanswered_question_occurrences(college_id, question_key, created_at DESC);

ALTER TABLE unanswered_question_occurrences ENABLE ROW LEVEL SECURITY;
ALTER TABLE unanswered_question_occurrences FORCE ROW LEVEL SECURITY;

CREATE POLICY unanswered_occurrences_tenant_select
    ON unanswered_question_occurrences
    FOR SELECT
    USING (college_id = current_app_tenant() OR is_platform_super_admin());

CREATE POLICY unanswered_occurrences_tenant_insert
    ON unanswered_question_occurrences
    FOR INSERT
    WITH CHECK (
        is_platform_super_admin()
        OR (
            college_id = current_app_tenant()
            AND session_id IS NOT NULL
            AND message_id IS NOT NULL
            AND EXISTS (
                SELECT 1
                FROM chat_sessions AS chat_session
                JOIN chat_messages AS chat_message
                  ON chat_message.session_id = chat_session.id
                WHERE chat_session.id = unanswered_question_occurrences.session_id
                  AND chat_session.college_id = unanswered_question_occurrences.college_id
                  AND chat_message.id = unanswered_question_occurrences.message_id
                  AND lower(chat_message.sender_role) = 'user'
            )
        )
    );

GRANT SELECT, INSERT ON unanswered_question_occurrences TO college_app_user;
REVOKE UPDATE, DELETE ON unanswered_question_occurrences FROM college_app_user;
