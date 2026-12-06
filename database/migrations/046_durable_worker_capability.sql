-- Phase 20.2: replace the dispatcher's platform-super-admin context with a
-- narrowly scoped signed capability. Apply after migration 045.
BEGIN;

CREATE OR REPLACE FUNCTION public.is_durable_worker_context()
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, auth_private
AS $function$
    SELECT auth_private.is_request_context_valid()
       AND current_setting('app.current_user_id', true) = '00000000-0000-4000-8000-000000000020'
       AND COALESCE(current_setting('app.current_college_id', true), '') = ''
       AND COALESCE(current_setting('app.is_super_admin', true), '0') = '0';
$function$;
REVOKE ALL ON FUNCTION public.is_durable_worker_context() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.is_durable_worker_context() TO college_app_user;

REVOKE DELETE ON public.durable_task_outbox FROM college_app_user;

CREATE TABLE IF NOT EXISTS public.worker_reconciliation_tenants (
    college_id uuid PRIMARY KEY REFERENCES public.colleges(id) ON DELETE CASCADE
);
ALTER TABLE public.worker_reconciliation_tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.worker_reconciliation_tenants FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS worker_reconciliation_tenants_select ON public.worker_reconciliation_tenants;
CREATE POLICY worker_reconciliation_tenants_select ON public.worker_reconciliation_tenants
    FOR SELECT USING (public.is_durable_worker_context() OR public.is_platform_super_admin());
DROP POLICY IF EXISTS worker_reconciliation_tenants_trigger_insert ON public.worker_reconciliation_tenants;
CREATE POLICY worker_reconciliation_tenants_trigger_insert ON public.worker_reconciliation_tenants
    FOR INSERT WITH CHECK (current_user <> 'college_app_user');
REVOKE ALL PRIVILEGES ON TABLE public.worker_reconciliation_tenants FROM college_app_user;
GRANT SELECT ON public.worker_reconciliation_tenants TO college_app_user;

-- Keep a UUID-only directory so the worker can iterate tenants without giving
-- its system context cross-tenant access to business tables.
INSERT INTO public.worker_reconciliation_tenants (college_id)
SELECT id FROM public.colleges
ON CONFLICT (college_id) DO NOTHING;

CREATE OR REPLACE FUNCTION public.register_worker_reconciliation_tenant()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $function$
BEGIN
    INSERT INTO public.worker_reconciliation_tenants (college_id)
    VALUES (NEW.id)
    ON CONFLICT (college_id) DO NOTHING;
    RETURN NEW;
END;
$function$;
REVOKE ALL ON FUNCTION public.register_worker_reconciliation_tenant() FROM PUBLIC;
DROP TRIGGER IF EXISTS trg_register_worker_reconciliation_tenant ON public.colleges;
CREATE TRIGGER trg_register_worker_reconciliation_tenant
    AFTER INSERT ON public.colleges
    FOR EACH ROW EXECUTE FUNCTION public.register_worker_reconciliation_tenant();

DROP POLICY IF EXISTS durable_task_outbox_tenant_access ON public.durable_task_outbox;
CREATE POLICY durable_task_outbox_tenant_access ON public.durable_task_outbox
    FOR ALL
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
