-- Phase 20.1: durable Celery dispatch ledger. This is a LOCAL migration file;
-- do not run against production without the normal migration approval process.
CREATE TABLE IF NOT EXISTS public.durable_task_outbox (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    college_id uuid NOT NULL REFERENCES public.colleges(id) ON DELETE CASCADE,
    task_name text NOT NULL,
    task_args jsonb NOT NULL,
    queue_name text,
    countdown_seconds integer NOT NULL DEFAULT 0 CHECK (countdown_seconds >= 0),
    dedupe_key text NOT NULL,
    state text NOT NULL DEFAULT 'PENDING'
        CHECK (state IN ('PENDING','PUBLISHING','PUBLISHED','RUNNING','COMPLETED','FAILED')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    available_at timestamptz NOT NULL DEFAULT now(),
    lease_token text,
    lease_expires_at timestamptz,
    execution_expires_at timestamptz,
    execution_token text,
    last_attempt_at timestamptz,
    published_at timestamptz,
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_durable_task_outbox_tenant_dedupe UNIQUE (college_id, dedupe_key)
);

CREATE INDEX IF NOT EXISTS idx_durable_task_outbox_reconcile
    ON public.durable_task_outbox (state, available_at, lease_expires_at, created_at)
    WHERE state IN ('PENDING','PUBLISHING','PUBLISHED','RUNNING');

ALTER TABLE public.durable_task_outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.durable_task_outbox FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS durable_task_outbox_tenant_access ON public.durable_task_outbox;
CREATE POLICY durable_task_outbox_tenant_access ON public.durable_task_outbox
    FOR ALL
    USING (college_id = public.current_app_tenant() OR public.is_platform_super_admin())
    WITH CHECK (college_id = public.current_app_tenant() OR public.is_platform_super_admin());
REVOKE DELETE ON public.durable_task_outbox FROM college_app_user;
GRANT SELECT, INSERT, UPDATE ON public.durable_task_outbox TO college_app_user;
