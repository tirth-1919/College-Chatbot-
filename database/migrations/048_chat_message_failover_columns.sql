-- Migration 048: Ensure chat_messages failover telemetry columns exist
-- Matches SQLAlchemy ChatMessage model fields safely and idempotently.

ALTER TABLE public.chat_messages
  ADD COLUMN IF NOT EXISTS answer_mode VARCHAR(30),
  ADD COLUMN IF NOT EXISTS actual_provider VARCHAR(50),
  ADD COLUMN IF NOT EXISTS actual_model VARCHAR(100),
  ADD COLUMN IF NOT EXISTS fallback_reason TEXT,
  ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS request_duration_ms INTEGER;
