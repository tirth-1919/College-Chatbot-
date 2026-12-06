-- Remove destructive access from the durable outbox on databases that have
-- already applied migrations 045 or 046.
BEGIN;

REVOKE DELETE ON TABLE public.durable_task_outbox FROM PUBLIC, college_app_user;

DROP POLICY IF EXISTS durable_task_outbox_tenant_access
    ON public.durable_task_outbox;
DROP POLICY IF EXISTS durable_task_outbox_select
    ON public.durable_task_outbox;
DROP POLICY IF EXISTS durable_task_outbox_insert
    ON public.durable_task_outbox;
DROP POLICY IF EXISTS durable_task_outbox_update
    ON public.durable_task_outbox;

CREATE POLICY durable_task_outbox_select
    ON public.durable_task_outbox
    FOR SELECT
    USING (
        college_id = public.current_app_tenant()
        OR public.is_platform_super_admin()
        OR public.is_durable_worker_context()
    );

CREATE POLICY durable_task_outbox_insert
    ON public.durable_task_outbox
    FOR INSERT
    WITH CHECK (
        college_id = public.current_app_tenant()
        OR public.is_platform_super_admin()
    );

CREATE POLICY durable_task_outbox_update
    ON public.durable_task_outbox
    FOR UPDATE
    USING (
        college_id = public.current_app_tenant()
        OR public.is_platform_super_admin()
        OR public.is_durable_worker_context()
    )
    WITH CHECK (
        college_id = public.current_app_tenant()
        OR public.is_platform_super_admin()
        OR public.is_durable_worker_context()
    );

COMMIT;

-- Rollback requires a separately reviewed migration. Regranting DELETE or
-- restoring an ALL policy would re-enable destructive worker access.
