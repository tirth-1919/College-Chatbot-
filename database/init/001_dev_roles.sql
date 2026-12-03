-- ==============================================================================
-- DEVELOPMENT ROLES AND PERMISSIONS FOR LOCAL ENVIRONMENT
-- ==============================================================================
-- Uses simple local credentials for development.
-- ==============================================================================

-- 1. Application role for development
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'college_app_user') THEN
        CREATE ROLE college_app_user WITH LOGIN PASSWORD 'postgres';
    ELSE
        ALTER ROLE college_app_user WITH LOGIN PASSWORD 'postgres';
    END IF;
END
$$;

-- 2. Initial schema grants for development
GRANT USAGE ON SCHEMA public TO college_app_user;
GRANT CREATE ON SCHEMA public TO college_app_user;
