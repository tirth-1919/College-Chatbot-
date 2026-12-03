-- Add tenant-scoped review state for negative answer feedback.
-- Rollback: DROP INDEX IF EXISTS public.ix_feedback_review_queue;
--           ALTER TABLE public.feedback DROP CONSTRAINT IF EXISTS ck_feedback_review_status;
--           ALTER TABLE public.feedback DROP COLUMN IF EXISTS review_notes,
--             DROP COLUMN IF EXISTS reviewed_at,
--             DROP COLUMN IF EXISTS reviewed_by_user_id,
--             DROP COLUMN IF EXISTS review_status;

ALTER TABLE public.feedback
    ADD COLUMN IF NOT EXISTS review_status VARCHAR(20) NOT NULL DEFAULT 'OPEN',
    ADD COLUMN IF NOT EXISTS reviewed_by_user_id UUID
        REFERENCES public.users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS review_notes TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'ck_feedback_review_status'
          AND conrelid = 'public.feedback'::regclass
    ) THEN
        ALTER TABLE public.feedback
            ADD CONSTRAINT ck_feedback_review_status
            CHECK (review_status IN ('OPEN', 'IN_PROGRESS', 'RESOLVED', 'DISMISSED'));
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS ix_feedback_review_queue
    ON public.feedback (college_id, review_status, created_at DESC)
    WHERE rating < 0;
