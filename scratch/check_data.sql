SET ROLE college_app_user;
SELECT 'colleges' AS tbl, count(*) FROM colleges
UNION ALL SELECT 'users', count(*) FROM users
UNION ALL SELECT 'memberships', count(*) FROM college_memberships
UNION ALL SELECT 'chat_sessions', count(*) FROM chat_sessions;
RESET ROLE;
