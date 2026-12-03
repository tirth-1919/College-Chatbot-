-- Expose the embedding/indexing phase separately from PDF extraction.
ALTER TYPE public.document_status
    ADD VALUE IF NOT EXISTS 'INDEXING';
