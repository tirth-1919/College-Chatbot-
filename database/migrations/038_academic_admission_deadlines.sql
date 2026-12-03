-- Store explicit, College Admin-reviewed admission deadlines on course records.
-- Rollback: ALTER TABLE public.academic_courses
--           DROP COLUMN IF EXISTS admission_deadline,
--           DROP COLUMN IF EXISTS admission_deadline_name;

ALTER TABLE public.academic_courses
    ADD COLUMN IF NOT EXISTS admission_deadline_name VARCHAR(255),
    ADD COLUMN IF NOT EXISTS admission_deadline DATE;
