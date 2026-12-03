-- Enforce per-college academic record uniqueness against concurrent admin writes.
-- Existing duplicate data must be reviewed before this migration can be applied.
CREATE UNIQUE INDEX IF NOT EXISTS uq_academic_courses_college_name_ci
    ON academic_courses (college_id, lower(btrim(course_name)));

CREATE UNIQUE INDEX IF NOT EXISTS uq_academic_fees_natural_key
    ON academic_fees (
        college_id,
        course_id,
        (COALESCE(semester_number, 0)),
        fee_type,
        (COALESCE(academic_year, ''))
    );
