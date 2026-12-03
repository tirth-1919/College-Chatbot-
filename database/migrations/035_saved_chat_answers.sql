-- Persist signed-in students' saved assistant answers per college tenant.
-- Rollback: DROP TABLE IF EXISTS public.saved_chat_answers;
CREATE TABLE IF NOT EXISTS public.saved_chat_answers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    college_id UUID NOT NULL REFERENCES public.colleges(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    message_id UUID NOT NULL REFERENCES public.chat_messages(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_saved_chat_answer_user_message UNIQUE (user_id, message_id)
);

CREATE INDEX IF NOT EXISTS ix_saved_chat_answers_user_college_created
    ON public.saved_chat_answers (user_id, college_id, created_at DESC);

ALTER TABLE public.saved_chat_answers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.saved_chat_answers FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.saved_chat_answers FROM PUBLIC;
GRANT SELECT, INSERT, DELETE ON TABLE public.saved_chat_answers TO college_app_user;

DROP POLICY IF EXISTS p_saved_chat_answers_user_tenant ON public.saved_chat_answers;
CREATE POLICY p_saved_chat_answers_user_tenant ON public.saved_chat_answers
    FOR ALL
    USING (
        user_id = public.current_app_user_id()
        AND college_id = public.current_app_tenant()
    )
    WITH CHECK (
        user_id = public.current_app_user_id()
        AND college_id = public.current_app_tenant()
        AND EXISTS (
            SELECT 1
            FROM public.chat_messages AS message
            JOIN public.chat_sessions AS chat_session
              ON chat_session.id = message.session_id
            WHERE message.id = saved_chat_answers.message_id
              AND message.sender_role = 'assistant'
              AND chat_session.college_id = saved_chat_answers.college_id
              AND chat_session.user_id = saved_chat_answers.user_id
        )
    );

COMMENT ON TABLE public.saved_chat_answers IS
    'Assistant answers saved by a student; protected by signed user and tenant context.';
