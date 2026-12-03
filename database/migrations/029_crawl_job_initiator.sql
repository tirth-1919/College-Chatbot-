-- Preserve the authenticated college-admin identity for worker operations that
-- require existing RLS policies (for example, pending gallery image inserts).
-- The column remains nullable for legacy jobs and worker-created schedules.
ALTER TABLE crawl_jobs
    ADD COLUMN IF NOT EXISTS initiated_by_user_id UUID
        REFERENCES users(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS ix_crawl_jobs_initiator
    ON crawl_jobs (initiated_by_user_id);
