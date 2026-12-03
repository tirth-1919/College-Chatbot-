\echo '=== LOCAL DOCKER DB (college_chatbot_postgres) ==='
SELECT count(*) AS total_tables FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE';
SELECT table_name, (SELECT 'yes') AS checked FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name;
\echo '=== ROW COUNTS (as college_app_user, app role) ==='
SET ROLE college_app_user;
SELECT 'colleges' t, count(*) FROM colleges
UNION ALL SELECT 'users', count(*) FROM users
UNION ALL SELECT 'memberships', count(*) FROM college_memberships
UNION ALL SELECT 'chat_sessions', count(*) FROM chat_sessions
UNION ALL SELECT 'chat_messages', count(*) FROM chat_messages
UNION ALL SELECT 'documents', count(*) FROM documents
UNION ALL SELECT 'knowledge_chunks', count(*) FROM knowledge_chunks
UNION ALL SELECT 'website_sources', count(*) FROM website_sources
UNION ALL SELECT 'audit_logs', count(*) FROM audit_logs;
RESET ROLE;
\echo '=== WHERE DID APP CONNECT? (active backends) ==='
SELECT pid, usename, application_name, client_addr, state FROM pg_stat_activity WHERE datname='postgres' AND usename NOT IN ('postgres');
 