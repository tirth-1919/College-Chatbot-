-- Durable global settings and least-privilege cleanup for inherited Supabase grants.
-- Apply only after reviewing the target database and confirming it is isolated.
-- Rollback: drop the new table and restore prior grants only if explicitly required.

CREATE TABLE IF NOT EXISTS public.system_settings (
    key VARCHAR(80) PRIMARY KEY,
    value JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_by UUID REFERENCES public.users(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE public.system_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.system_settings FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.system_settings FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE public.system_settings TO college_app_user;

DROP POLICY IF EXISTS system_settings_super_admin ON public.system_settings;
CREATE POLICY system_settings_super_admin ON public.system_settings
    FOR ALL
    USING (public.is_platform_super_admin())
    WITH CHECK (public.is_platform_super_admin());

-- These privileges bypass row-level policy checks and are not needed by API clients.
REVOKE TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA public FROM anon, authenticated;

-- Provider configurations and provider telemetry are platform-wide and visible
-- only to Super Admins. The backend may append telemetry, but application users
-- cannot read or alter it directly.
ALTER TABLE public.ai_provider_configs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_provider_configs FORCE ROW LEVEL SECURITY;
ALTER TABLE public.ai_provider_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_provider_events FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.ai_provider_configs, public.ai_provider_events FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.ai_provider_configs TO college_app_user;
GRANT SELECT, INSERT ON TABLE public.ai_provider_events TO college_app_user;

DROP POLICY IF EXISTS ai_provider_configs_super_admin ON public.ai_provider_configs;
CREATE POLICY ai_provider_configs_super_admin ON public.ai_provider_configs
    FOR ALL
    USING (public.is_platform_super_admin())
    WITH CHECK (public.is_platform_super_admin());

DROP POLICY IF EXISTS ai_provider_events_super_admin_read ON public.ai_provider_events;
DROP POLICY IF EXISTS ai_provider_events_backend_insert ON public.ai_provider_events;
CREATE POLICY ai_provider_events_super_admin_read ON public.ai_provider_events
    FOR SELECT
    USING (public.is_platform_super_admin());
CREATE POLICY ai_provider_events_backend_insert ON public.ai_provider_events
    FOR INSERT
    WITH CHECK (TRUE);

-- Audit rows are immutable to application roles. College admins can read and
-- append only their own tenant's entries; platform admins can read/append all.
ALTER TABLE public.audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.audit_logs FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.audit_logs FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT ON TABLE public.audit_logs TO college_app_user;

DROP POLICY IF EXISTS audit_logs_tenant_select ON public.audit_logs;
DROP POLICY IF EXISTS audit_logs_tenant_insert ON public.audit_logs;
CREATE POLICY audit_logs_tenant_select ON public.audit_logs
    FOR SELECT
    USING (
        public.is_platform_super_admin()
        OR (
            college_id = public.current_app_tenant()
            AND public.is_current_college_admin()
        )
    );
CREATE POLICY audit_logs_tenant_insert ON public.audit_logs
    FOR INSERT
    WITH CHECK (
        public.is_platform_super_admin()
        OR (
            college_id = public.current_app_tenant()
            AND public.is_current_college_admin()
        )
    );
