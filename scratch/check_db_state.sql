SELECT
  (SELECT count(*) FROM pg_roles WHERE rolname='college_app_user') AS app_role_exists,
  (SELECT count(*) FROM information_schema.tables WHERE table_schema='public') AS public_tables;
