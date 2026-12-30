# Phase 20 Migration 044 — Production SQL Review Guide

**Status:** Review package only — production execution requires explicit approval
**Repository:** `College-Chatbot-`
**Branch:** `main`
**Committed migration:** [`database/migrations/044_durable_worker_leases.sql`](../database/migrations/044_durable_worker_leases.sql)
**Commit:** `a1f890be9953868a07295d4811b69fe64e13c386`

This guide is limited to migration 044. It contains read-only checks, a
transaction-wrapped copy of the committed migration SQL, and post-migration
verification. No production SQL has been run as part of preparing this guide.

## Copy/paste and approval instructions

1. Select the intended production Supabase project in SQL Editor and record
   the project identity through the approved operational process. Do not put
   credentials or secret values in the review record.
2. Paste and run **Section 2 only** first. Review and record all results.
   Do not proceed if a stop condition is met.
3. The execution block in Section 3 is **approval-gated**. Do not paste or run
   it until the authorized production owner has explicitly approved execution
   of migration 044.
4. After approval, submit the entire execution block in Section 3 as one
   script so `BEGIN`, `SET LOCAL`, the guards, migration statements, and
   `COMMIT` run in the same transaction.
5. If execution reports an error, do not treat the migration as successful.
   Do not manually issue `COMMIT`. If the transaction remains open or aborted,
   issue `ROLLBACK` in that session, then inspect the database before any
   retry.
6. After a successful commit, run Section 4 and compare its constraint,
   RLS, and permission results with the Section 2 baseline.

The migration uses normal index creation inside a transaction, not
`CREATE INDEX CONCURRENTLY`. The `ALTER TABLE` locks are held until commit;
index building can take time and affect writes. Schedule an approved
low-traffic window.

## 1. Production database findings

### Confirmed findings supplied for this review

- `public.colleges` exists.
- `public.crawl_jobs` exists.
- `public.documents` exists.
- `public.crawl_jobs.status` exists and is `USER-DEFINED`.
- `public.documents.processing_status` exists and is `USER-DEFINED`.
- The ten Phase 20 lease/idempotency columns are absent:
  `idempotency_key`, `lease_owner`, `lease_expires_at`,
  `last_heartbeat_at`, and `attempt_count` on both `crawl_jobs` and
  `documents`.
- `public.durable_task_outbox` does not exist.
- `public.worker_reconciliation_tenants` does not exist.
- `college_app_user.rolsuper = false`.
- `college_app_user.rolbypassrls = false`.
- Existing indexes on `crawl_jobs` and `documents` were inspected. Their names
  and definitions were not included in the findings supplied for this guide;
  Section 2 checks for name conflicts and prints current definitions.

### Migration history is unknown

These schema findings do not establish which migrations have historically
been applied. No authoritative production migration ledger or execution
history was supplied. The missing Phase 20 objects are not proof that earlier
migrations were or were not applied. Record execution of 044 only after its
approved run and successful post-migration verification.

### Scope of migration 044

Migration 044 adds five columns to each existing tenant job table and creates
four indexes. It adds no constraints, does not alter existing constraints,
does not modify RLS or grants, and does not create either the outbox or
reconciliation-tenant table.

The unique idempotency indexes are partial indexes over non-null keys. With
the idempotency columns confirmed absent before the migration, no existing
values can duplicate; the newly added columns start as `NULL`, which those
partial indexes exclude. If either idempotency column is unexpectedly present,
stop and investigate rather than applying this package.

## 2. Read-only preflight SQL

Run this whole section before requesting approval to execute migration 044.
The SQL is read-only; the duplicate check uses a read-only `DO` block and
raises an exception if duplicate non-null idempotency keys are found in an
unexpected pre-existing column.

```sql
-- Required relations.
SELECT
    to_regclass('public.colleges') AS colleges,
    to_regclass('public.crawl_jobs') AS crawl_jobs,
    to_regclass('public.documents') AS documents,
    to_regclass('public.durable_task_outbox') AS durable_task_outbox,
    to_regclass('public.worker_reconciliation_tenants') AS worker_reconciliation_tenants;

-- Application-role security attributes.
SELECT rolname, rolsuper, rolbypassrls, rolinherit
FROM pg_roles
WHERE rolname = 'college_app_user';

-- Required status columns and all ten migration columns.
-- Expected: the status columns exist and the ten migration columns are MISSING.
WITH expected(table_name, column_name, expected_type) AS (
    VALUES
        ('crawl_jobs', 'status', 'USER-DEFINED'),
        ('documents', 'processing_status', 'USER-DEFINED'),
        ('crawl_jobs', 'idempotency_key', 'text'),
        ('crawl_jobs', 'lease_owner', 'text'),
        ('crawl_jobs', 'lease_expires_at', 'timestamp with time zone'),
        ('crawl_jobs', 'last_heartbeat_at', 'timestamp with time zone'),
        ('crawl_jobs', 'attempt_count', 'integer'),
        ('documents', 'idempotency_key', 'text'),
        ('documents', 'lease_owner', 'text'),
        ('documents', 'lease_expires_at', 'timestamp with time zone'),
        ('documents', 'last_heartbeat_at', 'timestamp with time zone'),
        ('documents', 'attempt_count', 'integer')
)
SELECT
    e.table_name,
    e.column_name,
    e.expected_type,
    CASE
        WHEN c.column_name IS NULL THEN 'MISSING'
        ELSE c.data_type
    END AS actual_type,
    c.udt_name,
    c.is_nullable,
    c.column_default
FROM expected e
LEFT JOIN information_schema.columns c
    ON c.table_schema = 'public'
   AND c.table_name = e.table_name
   AND c.column_name = e.column_name
ORDER BY e.table_name, e.column_name;

-- List existing indexes and their full definitions on both target tables.
SELECT schemaname, tablename, indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'public'
  AND tablename IN ('crawl_jobs', 'documents')
ORDER BY tablename, indexname;

-- Check all four expected index names for conflicts and show definitions.
-- Expected before migration: existing_object_kind is NULL for all four.
WITH expected(index_name, expected_definition) AS (
    VALUES
        (
            'uq_crawl_jobs_idempotency_key',
            'CREATE UNIQUE INDEX uq_crawl_jobs_idempotency_key ON crawl_jobs (idempotency_key) WHERE idempotency_key IS NOT NULL'
        ),
        (
            'uq_documents_idempotency_key',
            'CREATE UNIQUE INDEX uq_documents_idempotency_key ON documents (idempotency_key) WHERE idempotency_key IS NOT NULL'
        ),
        (
            'idx_crawl_jobs_lease_recovery',
            'CREATE INDEX idx_crawl_jobs_lease_recovery ON crawl_jobs (status, lease_expires_at)'
        ),
        (
            'idx_documents_lease_recovery',
            'CREATE INDEX idx_documents_lease_recovery ON documents (processing_status, lease_expires_at)'
        )
)
SELECT
    e.index_name,
    e.expected_definition,
    c.relkind AS existing_object_kind,
    CASE
        WHEN c.relkind IN ('i', 'I') THEN pg_get_indexdef(c.oid)
        ELSE NULL
    END AS actual_definition
FROM expected e
LEFT JOIN pg_class c
    ON c.relnamespace = 'public'::regnamespace
   AND c.relname = e.index_name
ORDER BY e.index_name;

-- Existing constraints; retain this output for post-migration comparison.
SELECT
    conrelid::regclass AS table_name,
    conname,
    contype,
    pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE conrelid IN (
    to_regclass('public.crawl_jobs'),
    to_regclass('public.documents')
)
ORDER BY table_name, conname;

-- Baseline RLS settings and college_app_user permissions.
SELECT
    t.table_name,
    c.relrowsecurity AS rls_enabled,
    c.relforcerowsecurity AS rls_forced,
    has_table_privilege('college_app_user', t.table_name, 'SELECT') AS app_select,
    has_table_privilege('college_app_user', t.table_name, 'INSERT') AS app_insert,
    has_table_privilege('college_app_user', t.table_name, 'UPDATE') AS app_update,
    has_table_privilege('college_app_user', t.table_name, 'DELETE') AS app_delete,
    has_table_privilege('college_app_user', t.table_name, 'TRUNCATE') AS app_truncate,
    has_table_privilege('college_app_user', t.table_name, 'REFERENCES') AS app_references,
    has_table_privilege('college_app_user', t.table_name, 'TRIGGER') AS app_trigger
FROM (
    VALUES
        ('public.crawl_jobs'::regclass),
        ('public.documents'::regclass)
) AS t(table_name)
JOIN pg_class c ON c.oid = t.table_name;

-- Check duplicate-key risk if either idempotency column unexpectedly exists.
-- If a key column is absent, it cannot contain existing duplicate values.
DO $duplicate_check$
DECLARE
    v_duplicate_groups bigint;
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'crawl_jobs'
          AND column_name = 'idempotency_key'
    ) THEN
        EXECUTE
            'SELECT count(*) FROM (
                SELECT idempotency_key
                FROM public.crawl_jobs
                WHERE idempotency_key IS NOT NULL
                GROUP BY idempotency_key
                HAVING count(*) > 1
            ) AS duplicate_keys'
        INTO v_duplicate_groups;

        IF v_duplicate_groups > 0 THEN
            RAISE EXCEPTION
                'Preflight stopped: crawl_jobs has % duplicate non-null idempotency keys',
                v_duplicate_groups;
        END IF;
    ELSE
        RAISE NOTICE
            'crawl_jobs.idempotency_key is absent; no existing key values can duplicate';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'documents'
          AND column_name = 'idempotency_key'
    ) THEN
        EXECUTE
            'SELECT count(*) FROM (
                SELECT idempotency_key
                FROM public.documents
                WHERE idempotency_key IS NOT NULL
                GROUP BY idempotency_key
                HAVING count(*) > 1
            ) AS duplicate_keys'
        INTO v_duplicate_groups;

        IF v_duplicate_groups > 0 THEN
            RAISE EXCEPTION
                'Preflight stopped: documents has % duplicate non-null idempotency keys',
                v_duplicate_groups;
        END IF;
    ELSE
        RAISE NOTICE
            'documents.idempotency_key is absent; no existing key values can duplicate';
    END IF;
END
$duplicate_check$;
```

### Preflight expected results and stop conditions

- The three required tables exist; the two later Phase 20 tables remain absent.
- `college_app_user` exists with `rolsuper = false` and
  `rolbypassrls = false`.
- `crawl_jobs.status` and `documents.processing_status` exist and report
  `USER-DEFINED`.
- All ten migration columns report `MISSING`.
- The four expected index names have no existing object in `public`.
- The duplicate check completes without exception. With the key columns absent,
  it reports notices that no existing key values can duplicate.
- Capture the existing index definitions, constraints, RLS state, and
  app-role permissions as the baseline for post-migration comparison.

Stop and investigate if any prerequisite is missing, any migration column
already exists, any expected index name is occupied, duplicate keys are
reported, or the role security attributes differ from the confirmed findings.
Do not treat an index name alone as proof that an existing index has the
expected definition.

## 3. Migration 044 execution SQL — explicit approval required

**Do not execute this section until the authorized production owner explicitly
approves the migration.** This block contains the exact committed migration
statements, surrounded by transaction handling, local search path, and
read-only prerequisite guards. The guards stop rather than silently accepting
existing columns or index-name conflicts.

```sql
BEGIN;

SET LOCAL search_path = public, pg_catalog;

DO $preflight$
BEGIN
    IF to_regclass('public.colleges') IS NULL
       OR to_regclass('public.crawl_jobs') IS NULL
       OR to_regclass('public.documents') IS NULL THEN
        RAISE EXCEPTION
            'Migration 044 stopped: public.colleges, public.crawl_jobs, and public.documents must exist';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'crawl_jobs'
          AND column_name = 'status'
          AND data_type = 'USER-DEFINED'
    ) THEN
        RAISE EXCEPTION
            'Migration 044 stopped: public.crawl_jobs.status is missing or is not USER-DEFINED';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'documents'
          AND column_name = 'processing_status'
          AND data_type = 'USER-DEFINED'
    ) THEN
        RAISE EXCEPTION
            'Migration 044 stopped: public.documents.processing_status is missing or is not USER-DEFINED';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_roles
        WHERE rolname = 'college_app_user'
          AND NOT rolsuper
          AND NOT rolbypassrls
    ) THEN
        RAISE EXCEPTION
            'Migration 044 stopped: college_app_user is missing or has unexpected superuser/BYPASSRLS attributes';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM (
            VALUES
                ('crawl_jobs', 'idempotency_key'),
                ('crawl_jobs', 'lease_owner'),
                ('crawl_jobs', 'lease_expires_at'),
                ('crawl_jobs', 'last_heartbeat_at'),
                ('crawl_jobs', 'attempt_count'),
                ('documents', 'idempotency_key'),
                ('documents', 'lease_owner'),
                ('documents', 'lease_expires_at'),
                ('documents', 'last_heartbeat_at'),
                ('documents', 'attempt_count')
        ) AS expected(table_name, column_name)
        JOIN pg_class t
          ON t.relnamespace = 'public'::regnamespace
         AND t.relname = expected.table_name
        JOIN pg_attribute a
          ON a.attrelid = t.oid
         AND a.attname = expected.column_name
         AND a.attnum > 0
         AND NOT a.attisdropped
    ) THEN
        RAISE EXCEPTION
            'Migration 044 stopped: one or more migration columns already exist; inspect the schema before proceeding';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relname IN (
              'uq_crawl_jobs_idempotency_key',
              'uq_documents_idempotency_key',
              'idx_crawl_jobs_lease_recovery',
              'idx_documents_lease_recovery'
          )
    ) THEN
        RAISE EXCEPTION
            'Migration 044 stopped: an expected index name already exists; inspect its definition before proceeding';
    END IF;
END
$preflight$;

-- Phase 20: non-destructive lease metadata on the existing tenant job ledger.
-- The existing crawl_jobs/documents rows remain the authoritative records;
-- Redis only carries notifications and Celery delivery.

ALTER TABLE crawl_jobs ADD COLUMN IF NOT EXISTS idempotency_key TEXT;
ALTER TABLE crawl_jobs ADD COLUMN IF NOT EXISTS lease_owner TEXT;
ALTER TABLE crawl_jobs ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ;
ALTER TABLE crawl_jobs ADD COLUMN IF NOT EXISTS last_heartbeat_at TIMESTAMPTZ;
ALTER TABLE crawl_jobs ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0;

ALTER TABLE documents ADD COLUMN IF NOT EXISTS idempotency_key TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS lease_owner TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS last_heartbeat_at TIMESTAMPTZ;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0;

CREATE UNIQUE INDEX IF NOT EXISTS uq_crawl_jobs_idempotency_key
    ON crawl_jobs (idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_idempotency_key
    ON documents (idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_crawl_jobs_lease_recovery
    ON crawl_jobs (status, lease_expires_at);
CREATE INDEX IF NOT EXISTS idx_documents_lease_recovery
    ON documents (processing_status, lease_expires_at);

COMMIT;
```

The SQL statements between the migration comments and `COMMIT` above are
copied from the committed migration. If any statement or guard errors, do not
report success and do not continue to post-migration success sign-off. Roll
back the open/aborted transaction with `ROLLBACK;` in that session, then
inspect catalog state and obtain a reviewed recovery decision before retrying.
Do not drop columns, indexes, tables, or data as a rollback shortcut.

## 4. Read-only post-migration verification SQL

Run this section only after the approved execution block reports success.
Compare the constraint, RLS, and permission results with the Section 2
baseline. Migration 044 is not expected to change those items.

```sql
-- Verify all ten columns, their types, nullability and defaults.
WITH expected(table_name, column_name, expected_type, expected_nullable, expected_default) AS (
    VALUES
        ('crawl_jobs', 'idempotency_key', 'text', 'YES', NULL::text),
        ('crawl_jobs', 'lease_owner', 'text', 'YES', NULL::text),
        ('crawl_jobs', 'lease_expires_at', 'timestamp with time zone', 'YES', NULL::text),
        ('crawl_jobs', 'last_heartbeat_at', 'timestamp with time zone', 'YES', NULL::text),
        ('crawl_jobs', 'attempt_count', 'integer', 'NO', '0'),
        ('documents', 'idempotency_key', 'text', 'YES', NULL::text),
        ('documents', 'lease_owner', 'text', 'YES', NULL::text),
        ('documents', 'lease_expires_at', 'timestamp with time zone', 'YES', NULL::text),
        ('documents', 'last_heartbeat_at', 'timestamp with time zone', 'YES', NULL::text),
        ('documents', 'attempt_count', 'integer', 'NO', '0')
)
SELECT
    e.table_name,
    e.column_name,
    e.expected_type,
    e.expected_nullable,
    e.expected_default,
    c.data_type AS actual_type,
    c.is_nullable AS actual_nullable,
    c.column_default AS actual_default,
    (
        c.column_name IS NOT NULL
        AND c.data_type = e.expected_type
        AND c.is_nullable = e.expected_nullable
        AND c.column_default IS NOT DISTINCT FROM e.expected_default
    ) AS matches_expected
FROM expected e
LEFT JOIN information_schema.columns c
    ON c.table_schema = 'public'
   AND c.table_name = e.table_name
   AND c.column_name = e.column_name
ORDER BY e.table_name, e.column_name;

-- Verify all four indexes, expected SQL definitions, predicates, key columns,
-- access method, uniqueness, validity and readiness.
WITH expected(
    index_name,
    table_name,
    expected_unique,
    expected_key_columns,
    expected_predicate,
    expected_definition
) AS (
    VALUES
        (
            'uq_crawl_jobs_idempotency_key',
            'crawl_jobs',
            TRUE,
            ARRAY['idempotency_key']::text[],
            'idempotency_key IS NOT NULL',
            'CREATE UNIQUE INDEX uq_crawl_jobs_idempotency_key ON crawl_jobs (idempotency_key) WHERE idempotency_key IS NOT NULL'
        ),
        (
            'uq_documents_idempotency_key',
            'documents',
            TRUE,
            ARRAY['idempotency_key']::text[],
            'idempotency_key IS NOT NULL',
            'CREATE UNIQUE INDEX uq_documents_idempotency_key ON documents (idempotency_key) WHERE idempotency_key IS NOT NULL'
        ),
        (
            'idx_crawl_jobs_lease_recovery',
            'crawl_jobs',
            FALSE,
            ARRAY['status', 'lease_expires_at']::text[],
            NULL::text,
            'CREATE INDEX idx_crawl_jobs_lease_recovery ON crawl_jobs (status, lease_expires_at)'
        ),
        (
            'idx_documents_lease_recovery',
            'documents',
            FALSE,
            ARRAY['processing_status', 'lease_expires_at']::text[],
            NULL::text,
            'CREATE INDEX idx_documents_lease_recovery ON documents (processing_status, lease_expires_at)'
        )
)
SELECT
    e.index_name,
    e.expected_definition,
    CASE
        WHEN c.relkind IN ('i', 'I') THEN pg_get_indexdef(c.oid)
        ELSE NULL
    END AS actual_definition,
    am.amname AS actual_access_method,
    i.indisunique AS is_unique,
    i.indisvalid AS is_valid,
    i.indisready AS is_ready,
    ARRAY(
        SELECT pg_get_indexdef(i.indexrelid, k.n, TRUE)
        FROM generate_series(1, i.indnkeyatts) AS k(n)
        ORDER BY k.n
    ) AS actual_key_columns,
    pg_get_expr(i.indpred, i.indrelid) AS actual_predicate,
    CASE
        WHEN i.indexrelid IS NULL THEN FALSE
        ELSE
            i.indrelid = to_regclass('public.' || e.table_name)
            AND i.indisunique = e.expected_unique
            AND am.amname = 'btree'
            AND i.indnkeyatts = cardinality(e.expected_key_columns)
            AND i.indnatts = cardinality(e.expected_key_columns)
            AND ARRAY(
                SELECT pg_get_indexdef(i.indexrelid, k.n, TRUE)
                FROM generate_series(1, i.indnkeyatts) AS k(n)
                ORDER BY k.n
            ) = e.expected_key_columns
            AND lower(
                replace(
                    regexp_replace(
                        replace(
                            replace(
                                COALESCE(pg_get_expr(i.indpred, i.indrelid), ''),
                                '(',
                                ''
                            ),
                            ')',
                            ''
                        ),
                        '[[:space:]]+',
                        '',
                        'g'
                    ),
                    '"',
                    ''
                )
            ) = lower(
                replace(
                    regexp_replace(
                        replace(
                            replace(
                                COALESCE(e.expected_predicate, ''),
                                '(',
                                ''
                            ),
                            ')',
                            ''
                        ),
                        '[[:space:]]+',
                        '',
                        'g'
                    ),
                    '"',
                    ''
                )
            )
    END AS definition_matches
FROM expected e
LEFT JOIN pg_class c
    ON c.relnamespace = 'public'::regnamespace
   AND c.relname = e.index_name
LEFT JOIN pg_index i
    ON i.indexrelid = c.oid
LEFT JOIN pg_am am
    ON am.oid = c.relam
ORDER BY e.index_name;

-- Compare with the preflight output; migration 044 adds or changes no constraints.
SELECT
    conrelid::regclass AS table_name,
    conname,
    contype,
    pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE conrelid IN (
    to_regclass('public.crawl_jobs'),
    to_regclass('public.documents')
)
ORDER BY table_name, conname;

-- Verify RLS settings and college_app_user permissions remain unchanged.
SELECT
    t.table_name,
    c.relrowsecurity AS rls_enabled,
    c.relforcerowsecurity AS rls_forced,
    has_table_privilege('college_app_user', t.table_name, 'SELECT') AS app_select,
    has_table_privilege('college_app_user', t.table_name, 'INSERT') AS app_insert,
    has_table_privilege('college_app_user', t.table_name, 'UPDATE') AS app_update,
    has_table_privilege('college_app_user', t.table_name, 'DELETE') AS app_delete,
    has_table_privilege('college_app_user', t.table_name, 'TRUNCATE') AS app_truncate,
    has_table_privilege('college_app_user', t.table_name, 'REFERENCES') AS app_references,
    has_table_privilege('college_app_user', t.table_name, 'TRIGGER') AS app_trigger
FROM (
    VALUES
        ('public.crawl_jobs'::regclass),
        ('public.documents'::regclass)
) AS t(table_name)
JOIN pg_class c ON c.oid = t.table_name;

SELECT rolname, rolsuper, rolbypassrls, rolinherit
FROM pg_roles
WHERE rolname = 'college_app_user';
```

Expected post-migration results: ten column rows with `matches_expected = true`;
four index rows with `definition_matches = true`, `is_valid = true`, and
`is_ready = true`; unchanged constraints, RLS settings, and app-role
permissions; and unchanged `college_app_user` security attributes.

## 5. Next migration plan

Only after migration 044 has been applied with approval and its verification
results recorded:

1. Review and prepare migration 045 separately.
2. Verify migration 045's prerequisites, SQL, RLS, grants, and postconditions.
3. Review and prepare migration 046 separately.
4. Verify migration 046's prerequisites, SQL, RLS, grants, trigger, and
   postconditions.

The inspected checkout contained no migration 047 file. This guide does not
invent or propose a migration 047.

## 6. Safety restrictions

- Do not connect to or execute SQL against production while preparing or
  reviewing this guide.
- Do not modify Supabase or production data.
- Do not change Render settings or deploy application code.
- Do not modify existing migration files.
- Do not run `migrate_and_seed.py`.
- Do not drop production tables, indexes, columns, or data as a rollback
  shortcut.
- Do not weaken RLS, tenant isolation, or the `college_app_user` security
  model.
- Do not proceed on a failed guard, unexplained preflight result, or failed
  post-migration verification.

## Execution record checklist

Record the following in the approved change-management record. Do not include
credentials, access tokens, or secret values.

- [ ] Production project identity and date/time of preflight recorded.
- [ ] Required relation and status-column checks passed.
- [ ] All ten migration columns were absent before execution.
- [ ] Four expected index names were absent before execution.
- [ ] Duplicate-key check completed with no exception.
- [ ] Existing indexes, constraints, RLS state, and app-role permissions
      captured as baseline.
- [ ] Explicit approval for migration 044 recorded before execution.
- [ ] Execution completed with `COMMIT`; no SQL errors occurred.
- [ ] All ten post-migration column checks passed.
- [ ] All four index definitions, validity, and readiness checks passed.
- [ ] Constraints, RLS state, and app-role permissions match the baseline.
- [ ] Post-migration outputs and operator/change reference recorded.

## Validation and production-change status

This is a documentation-only deliverable. No production SQL was executed; no
Supabase or Render changes were made; no application code was deployed; no
existing migration file was modified; and `migrate_and_seed.py` was not run.
