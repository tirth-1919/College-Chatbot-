-- Versioned, additive prompt-injection detection phrases.
-- Patterns are stored as literal phrases, never as executable regular expressions.
-- Rollback: DROP TABLE IF EXISTS public.prompt_injection_pattern_versions;

CREATE TABLE IF NOT EXISTS public.prompt_injection_pattern_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    pattern_key UUID NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    pattern_text VARCHAR(200) NOT NULL
        CHECK (char_length(btrim(pattern_text)) BETWEEN 3 AND 200),
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    created_by UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_prompt_injection_pattern_version UNIQUE (pattern_key, version)
);

CREATE INDEX IF NOT EXISTS ix_prompt_injection_pattern_latest
    ON public.prompt_injection_pattern_versions (pattern_key, version DESC);

ALTER TABLE public.prompt_injection_pattern_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.prompt_injection_pattern_versions FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.prompt_injection_pattern_versions FROM PUBLIC;
GRANT SELECT, INSERT ON TABLE public.prompt_injection_pattern_versions TO college_app_user;

CREATE POLICY prompt_injection_patterns_read
    ON public.prompt_injection_pattern_versions
    FOR SELECT
    USING (TRUE);

CREATE POLICY prompt_injection_patterns_super_admin_insert
    ON public.prompt_injection_pattern_versions
    FOR INSERT
    WITH CHECK (public.is_platform_super_admin());
