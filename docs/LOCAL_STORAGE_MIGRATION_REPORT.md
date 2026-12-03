# Local File Migration Inventory

Prepared during the local Supabase integration work. This report is an inventory only; no file was moved, uploaded, or deleted.

## Candidate files

| Local file | Size | SHA-256 | Database/Storage match | Disposition |
|---|---:|---|---|---|
| `storage/college-documents/11111111-1111-1111-1111-111111111111/e27c1094-142f-4f69-860a-98d192cdcfe1.pdf` | 2,858 bytes | `CCC65520B1349073694397EAD9E0DFCC8B3163036DE192CFA919307FBA0BECC1` | A PostgreSQL document record and one object in the configured private `college-documents` bucket were observed with the same reported size. This audit did not download the cloud object or compare its checksum. The filename-derived object path is `11111111-1111-1111-1111-111111111111/e27c1094-142f-4f69-860a-98d192cdcfe1.pdf`; verify the actual Storage object path before any migration action. | Preserve local original. Confirm owner, object path, and cloud checksum in an isolated environment; treat the existing local file as a production-migration candidate until verified. |

## Other inspected directories

No files were found under `storage/college-assets`, `backend/storage/college-documents`, or `backend/storage/college-assets` at inventory time. The empty `backend/storage/college-documents` directory is not treated as a file to migrate.

## Required follow-up before production migration

1. Confirm the document owner and college ID from the authoritative record.
2. Verify the exact existing bucket object path and compare its SHA-256 with the local file.
3. If the object is missing or differs, upload and verify it in an isolated test bucket first.
4. Review this inventory and obtain explicit approval before any production upload or local-original cleanup. Keep the local original until migration verification is complete.
