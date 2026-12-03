-- Durable tenant-scoped knowledge-gap review queue and append-only decision history.
-- Free-text proposals are never published directly; each answer must pass the
-- existing knowledge chunk review and explicit publication lifecycle.

CREATE TABLE IF NOT EXISTS unanswered_question_reviews (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    college_id UUID NOT NULL REFERENCES colleges(id) ON DELETE CASCADE,
    question_key VARCHAR(64) NOT NULL,
    question_text TEXT NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'OPEN'
        CHECK (status IN ('OPEN','IN_REVIEW','ANSWER_PROPOSED','RESOLVED','DISMISSED')),
    answer_chunk_id UUID REFERENCES knowledge_chunks(id) ON DELETE SET NULL,
    reviewed_by_user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_unanswered_question_tenant_key UNIQUE (college_id, question_key)
);
CREATE INDEX IF NOT EXISTS ix_unanswered_question_review_queue
    ON unanswered_question_reviews(college_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS unanswered_question_review_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    college_id UUID NOT NULL REFERENCES colleges(id) ON DELETE CASCADE,
    review_id UUID NOT NULL REFERENCES unanswered_question_reviews(id) ON DELETE CASCADE,
    changed_by_user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    action VARCHAR(40) NOT NULL,
    previous_status VARCHAR(30),
    new_status VARCHAR(30) NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_unanswered_question_history_review
    ON unanswered_question_review_history(college_id, review_id, created_at);

DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY['unanswered_question_reviews','unanswered_question_review_history'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY %I ON %I FOR SELECT USING (college_id = current_app_tenant() OR is_platform_super_admin())', t || '_tenant_select', t);
    EXECUTE format('CREATE POLICY %I ON %I FOR INSERT WITH CHECK (is_platform_super_admin() OR (college_id = current_app_tenant() AND EXISTS (SELECT 1 FROM users u WHERE u.id = current_app_user_id() AND u.role = ''COLLEGE_ADMIN'')))', t || '_tenant_insert', t);
    EXECUTE format('CREATE POLICY %I ON %I FOR UPDATE USING (is_platform_super_admin() OR (college_id = current_app_tenant() AND EXISTS (SELECT 1 FROM users u WHERE u.id = current_app_user_id() AND u.role = ''COLLEGE_ADMIN''))) WITH CHECK (is_platform_super_admin() OR (college_id = current_app_tenant() AND EXISTS (SELECT 1 FROM users u WHERE u.id = current_app_user_id() AND u.role = ''COLLEGE_ADMIN'')))', t || '_tenant_update', t);
    EXECUTE format('CREATE POLICY %I ON %I FOR DELETE USING (is_platform_super_admin() OR (college_id = current_app_tenant() AND EXISTS (SELECT 1 FROM users u WHERE u.id = current_app_user_id() AND u.role = ''COLLEGE_ADMIN'')))', t || '_tenant_delete', t);
  END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE ON unanswered_question_reviews TO college_app_user;
GRANT SELECT, INSERT ON unanswered_question_review_history TO college_app_user;
REVOKE DELETE ON unanswered_question_reviews, unanswered_question_review_history FROM college_app_user;
DROP POLICY IF EXISTS unanswered_question_reviews_tenant_delete ON unanswered_question_reviews;
DROP POLICY IF EXISTS unanswered_question_review_history_tenant_update ON unanswered_question_review_history;
DROP POLICY IF EXISTS unanswered_question_review_history_tenant_delete ON unanswered_question_review_history;
