-- Persist model identity on runtime health events for Super Admin reporting.
-- Historical events remain valid but cannot be attributed to an individual model.
-- Rollback: DROP INDEX IF EXISTS public.ix_ai_provider_events_model_created;
--           ALTER TABLE public.ai_provider_events
--             DROP COLUMN IF EXISTS provider_name,
--             DROP COLUMN IF EXISTS model_name;

ALTER TABLE public.ai_provider_events
    ADD COLUMN IF NOT EXISTS provider_name VARCHAR(50),
    ADD COLUMN IF NOT EXISTS model_name VARCHAR(100);

CREATE INDEX IF NOT EXISTS ix_ai_provider_events_model_created
    ON public.ai_provider_events (provider_name, model_name, created_at DESC);
