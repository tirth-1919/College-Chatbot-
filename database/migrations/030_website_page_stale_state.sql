-- Track removed pages only after a complete, non-truncated crawl. Existing
-- content is retained for audit and is not removed by this migration.
ALTER TABLE website_pages
    ADD COLUMN IF NOT EXISTS is_stale BOOLEAN NOT NULL DEFAULT FALSE;

CREATE INDEX IF NOT EXISTS ix_website_pages_tenant_source_stale
    ON website_pages (college_id, source_id, is_stale);
