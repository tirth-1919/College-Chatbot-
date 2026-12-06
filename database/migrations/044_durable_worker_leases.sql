-- Phase 20: non-destructive lease metadata on the existing tenant job ledger.
-- The existing crawl_jobs/documents rows remain the authoritative records;
-- Redis only carries notifications and Celery delivery.

ALTER TABLE crawl_jobs ADD COLUMN IF NOT EXISTS idempotency_key TEXT;
ALTER TABLE crawl_jobs ADD COLUMN IF NOT EXISTS lease_owner TEXT;
ALTER TABLE crawl_jobs ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ;
ALTER TABLE crawl_jobs ADD COLUMN IF NOT EXISTS last_heartbeat_at TIMESTAMPTZ;
ALTER TABLE crawl_jobs ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0;

ALTER TABLE documents ADD COLUMN IF NOT EXISTS idempotency_key TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS lease_owner TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS last_heartbeat_at TIMESTAMPTZ;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0;

CREATE UNIQUE INDEX IF NOT EXISTS uq_crawl_jobs_idempotency_key
    ON crawl_jobs (idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_idempotency_key
    ON documents (idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_crawl_jobs_lease_recovery
    ON crawl_jobs (status, lease_expires_at);
CREATE INDEX IF NOT EXISTS idx_documents_lease_recovery
    ON documents (processing_status, lease_expires_at);
