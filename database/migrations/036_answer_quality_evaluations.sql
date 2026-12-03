-- Persist sampled answer-quality evaluations without storing question/answer copies.
-- Rollback: DROP TABLE IF EXISTS public.answer_quality_evaluations;
CREATE TABLE IF NOT EXISTS public.answer_quality_evaluations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    college_id UUID NOT NULL REFERENCES public.colleges(id) ON DELETE CASCADE,
    session_id UUID NOT NULL REFERENCES public.chat_sessions(id) ON DELETE CASCADE,
    message_id UUID NOT NULL REFERENCES public.chat_messages(id) ON DELETE CASCADE,
    relevance_score DOUBLE PRECISION NOT NULL
        CHECK (relevance_score >= 0 AND relevance_score <= 100),
    completeness_score DOUBLE PRECISION NOT NULL
        CHECK (completeness_score >= 0 AND completeness_score <= 100),
    evidence_support_score DOUBLE PRECISION
        CHECK (evidence_support_score IS NULL OR (evidence_support_score >= 0 AND evidence_support_score <= 100)),
    evaluator_version VARCHAR(30) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_answer_quality_message UNIQUE (message_id)
);

CREATE INDEX IF NOT EXISTS ix_answer_quality_college_created
    ON public.answer_quality_evaluations (college_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_answer_quality_created
    ON public.answer_quality_evaluations (created_at DESC);

ALTER TABLE public.answer_quality_evaluations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.answer_quality_evaluations FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.answer_quality_evaluations FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON TABLE public.answer_quality_evaluations TO college_app_user;

CREATE POLICY answer_quality_tenant_select
    ON public.answer_quality_evaluations
    FOR SELECT
    USING (college_id = public.current_app_tenant() OR public.is_platform_super_admin());

CREATE POLICY answer_quality_system_insert
    ON public.answer_quality_evaluations
    FOR INSERT
    WITH CHECK (public.is_platform_super_admin());

CREATE POLICY answer_quality_system_update
    ON public.answer_quality_evaluations
    FOR UPDATE
    USING (public.is_platform_super_admin())
    WITH CHECK (public.is_platform_super_admin());
