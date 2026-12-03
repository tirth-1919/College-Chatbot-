# Phase 19 embedding-model rollout note

The live isolated Gemini key rejected `text-embedding-004` with HTTP 404 and accepted `gemini-embedding-001` with a 768-dimensional response. The configured pgvector dimension remains 768.

New knowledge chunks carry `chunk_metadata.embedding_model`. Vector retrieval now requires a model tag matching the configured embedding model. Existing untagged vectors are therefore withheld from semantic retrieval instead of being compared across model spaces. Reindexing an old chunk obtains a fresh vector and returns it to `PENDING_REVIEW`; it does not republish it.

Before any production release, update the runtime embedding model through the approved deployment configuration, verify key access, reindex each tenant's official website and PDF content, and have administrators review and republish the refreshed evidence. This repository change performs no production configuration or database operation.
