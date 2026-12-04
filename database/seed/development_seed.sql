-- ==============================================================================
-- Development Seed Data: development_seed.sql
-- Description: Inserts initial system configurations and test data for local development
-- Author: Senior Database Architect
-- ==============================================================================

-- 1. SEED AI PROVIDER CONFIGURATIONS
INSERT INTO ai_provider_configs (id, provider_name, model_name, is_primary, is_active, timeout_seconds, max_retries, temperature)
VALUES 
    ('00000000-0000-0000-0000-000000000001', 'gemini', 'gemini-1.5-flash', TRUE, TRUE, 15, 3, 0.2),
    ('00000000-0000-0000-0000-000000000002', 'gemini', 'text-embedding-004', FALSE, TRUE, 10, 3, 0.0),
    ('00000000-0000-0000-0000-000000000003', 'openai', 'gpt-4o-mini', FALSE, TRUE, 15, 2, 0.2)
ON CONFLICT (provider_name, model_name) DO UPDATE 
SET is_primary = EXCLUDED.is_primary, is_active = EXCLUDED.is_active;

-- 2. SEED SAMPLE COLLEGE TENANTS
-- College A: Ahmedabad Institute of Technology
INSERT INTO colleges (id, name, slug, official_domain, contact_email, contact_phone, status, is_active)
VALUES (
    '11111111-1111-1111-1111-111111111111',
    'Ahmedabad Institute of Technology',
    'ait-college',
    'aitindia.in',
    'admissions@aitindia.in',
    '+91-79-27663244',
    'APPROVED',
    TRUE
) ON CONFLICT (slug) DO NOTHING;

-- College B: RCTI College of Technology
INSERT INTO colleges (id, name, slug, official_domain, contact_email, contact_phone, status, is_active)
VALUES (
    '22222222-2222-2222-2222-222222222222',
    'RC Technical Institute',
    'rcti-college',
    'rcti.ac.in',
    'info@rcti.ac.in',
    '+91-79-27664785',
    'APPROVED',
    TRUE
) ON CONFLICT (slug) DO NOTHING;

-- 3. SEED USERS (Passwords hashed using standard bcrypt for test 'Admin@12345')
-- Super Admin
INSERT INTO users (id, email, hashed_password, full_name, role, is_verified, is_active)
VALUES (
    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
    'superadmin@platform.com',
    '$2b$12$d7i8vi1dSvqOXDHOWv4AGOhehnvGxjrUVuRCLFkph.ysyLDV1FtmG',
    'Global System Administrator',
    'SUPER_ADMIN',
    TRUE,
    TRUE
) ON CONFLICT (email) DO UPDATE SET hashed_password = EXCLUDED.hashed_password;

-- College Admin for AIT
INSERT INTO users (id, email, hashed_password, full_name, role, is_verified, is_active)
VALUES (
    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
    'admin@aitindia.in',
    '$2b$12$d7i8vi1dSvqOXDHOWv4AGOhehnvGxjrUVuRCLFkph.ysyLDV1FtmG',
    'AIT Chief Administrator',
    'COLLEGE_ADMIN',
    TRUE,
    TRUE
) ON CONFLICT (email) DO UPDATE SET hashed_password = EXCLUDED.hashed_password;

-- College Membership mapping admin to AIT
INSERT INTO college_memberships (college_id, user_id, role_in_college, is_primary)
VALUES (
    '11111111-1111-1111-1111-111111111111',
    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
    'ADMIN',
    TRUE
) ON CONFLICT (college_id, user_id) DO NOTHING;

-- Student User
INSERT INTO users (id, email, hashed_password, full_name, role, is_verified, is_active)
VALUES (
    'cccccccc-cccc-cccc-cccc-cccccccccccc',
    'student@gmail.com',
    '$2b$12$d7i8vi1dSvqOXDHOWv4AGOhehnvGxjrUVuRCLFkph.ysyLDV1FtmG',
    'Dharmik Vataliya',
    'STUDENT',
    TRUE,
    TRUE
) ON CONFLICT (email) DO UPDATE SET hashed_password = EXCLUDED.hashed_password;

-- Integration-test identities referenced by tests/config.py
INSERT INTO users (id, email, hashed_password, full_name, role, is_verified, is_active)
VALUES
    (
        'dddddddd-dddd-dddd-dddd-dddddddddddd',
        'campusai-test-superadmin@example.com',
        '$2b$12$d7i8vi1dSvqOXDHOWv4AGOhehnvGxjrUVuRCLFkph.ysyLDV1FtmG',
        'Isolated Test Super Admin',
        'SUPER_ADMIN',
        TRUE,
        TRUE
    ),
    (
        'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
        'campusai-test-college-admin@example.com',
        '$2b$12$d7i8vi1dSvqOXDHOWv4AGOhehnvGxjrUVuRCLFkph.ysyLDV1FtmG',
        'Isolated Test College Admin',
        'COLLEGE_ADMIN',
        TRUE,
        TRUE
    ),
    (
        'ffffffff-ffff-ffff-ffff-ffffffffffff',
        'campusai-test-student@example.com',
        '$2b$12$d7i8vi1dSvqOXDHOWv4AGOhehnvGxjrUVuRCLFkph.ysyLDV1FtmG',
        'Isolated Test Student',
        'STUDENT',
        TRUE,
        TRUE
    )
ON CONFLICT (email) DO UPDATE
SET hashed_password = EXCLUDED.hashed_password,
    full_name = EXCLUDED.full_name,
    role = EXCLUDED.role,
    is_verified = EXCLUDED.is_verified,
    is_active = EXCLUDED.is_active;

INSERT INTO college_memberships (college_id, user_id, role_in_college, is_primary)
SELECT '11111111-1111-1111-1111-111111111111'::uuid,
       account.id,
       'ADMIN'::membership_role,
       TRUE
FROM users AS account
WHERE account.email = 'campusai-test-college-admin@example.com'
UNION ALL
SELECT '11111111-1111-1111-1111-111111111111'::uuid,
       account.id,
       'VIEWER'::membership_role,
       FALSE
FROM users AS account
WHERE account.email = 'campusai-test-student@example.com'
ON CONFLICT (college_id, user_id) DO NOTHING;

