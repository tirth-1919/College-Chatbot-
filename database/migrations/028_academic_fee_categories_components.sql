-- Tenant-scoped fee detail support. Apply only after confirming the target is
-- the isolated local test database; no fee data is inserted or approved here.
ALTER TABLE academic_fees
    ADD COLUMN IF NOT EXISTS student_category VARCHAR(40),
    ADD COLUMN IF NOT EXISTS component_name VARCHAR(120);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_academic_fee_student_category'
          AND conrelid = 'academic_fees'::regclass
    ) THEN
        ALTER TABLE academic_fees
            ADD CONSTRAINT ck_academic_fee_student_category
            CHECK (student_category IS NULL OR student_category IN ('BOYS', 'TFW', 'GIRLS', 'ALL'));
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_academic_fee_annual_no_semester'
          AND conrelid = 'academic_fees'::regclass
    ) THEN
        ALTER TABLE academic_fees
            ADD CONSTRAINT ck_academic_fee_annual_no_semester
            CHECK (fee_type <> 'ANNUAL' OR semester_number IS NULL);
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_academic_fee_effective_dates'
          AND conrelid = 'academic_fees'::regclass
    ) THEN
        ALTER TABLE academic_fees
            ADD CONSTRAINT ck_academic_fee_effective_dates
            CHECK (effective_until IS NULL OR effective_from IS NULL OR effective_until >= effective_from);
    END IF;
END $$;

-- Replace the old key so category-specific and component-level rows can coexist.
DROP INDEX IF EXISTS uq_academic_fees_natural_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_academic_fees_natural_key_v2
    ON academic_fees (
        college_id,
        course_id,
        (COALESCE(semester_number, 0)),
        fee_type,
        (COALESCE(academic_year, '')),
        (COALESCE(student_category, '')),
        (COALESCE(component_name, '')),
        (COALESCE(effective_from, DATE '0001-01-01'))
    );

CREATE INDEX IF NOT EXISTS ix_academic_fees_category_lookup
    ON academic_fees (college_id, course_id, student_category, fee_type, academic_year, semester_number);
