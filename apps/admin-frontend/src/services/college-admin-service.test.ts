/**
 * Frontend tests for college-admin-service.ts — document upload methods.
 *
 * Tests verify:
 *  1. uploadDocumentBinary sends multipart/form-data to /upload-file, response contains document_id.
 *  2. uploadDocumentBinary surfaces error state on network error or non-200 response.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

// ---------------------------------------------------------------------------
// Mock the fetch global before any module is imported that depends on it.
// ---------------------------------------------------------------------------
const mockFetch = vi.fn();
vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
  if (String(input).endsWith("/auth/csrf")) {
    return Promise.resolve({
      ok: true,
      status: 204,
      headers: new Headers({ "X-CSRF-Token": "test-csrf-token" }),
    } as Response);
  }
  return mockFetch(input, init);
});

// Stub localStorage so adminApiRequest can read the auth token.
const mockStorage: Record<string, string> = {
  admin_session_active: "1",
  admin_college_id: "11111111-1111-1111-1111-111111111111",
};
vi.stubGlobal("localStorage", {
  getItem: (key: string) => mockStorage[key] ?? null,
  setItem: (key: string, value: string) => { mockStorage[key] = value; },
  removeItem: (key: string) => { delete mockStorage[key]; },
  clear: () => { Object.keys(mockStorage).forEach(k => delete mockStorage[k]); },
});

// ---------------------------------------------------------------------------
// Import the service AFTER stubs are in place.
// ---------------------------------------------------------------------------
import { collegeAdminService } from "./college-admin-service";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** Build a minimal Response-like object that fetch would return. */
function makeFetchResponse(body: unknown, status: number = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    headers: new Headers(),
  } as unknown as Response;
}

/** Create a minimal PDF File object (magic bytes "%PDF-" at start). */
function makePdfFile(name: string = "test.pdf"): File {
  const pdfBytes = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d]); // %PDF-
  return new File([pdfBytes], name, { type: "application/pdf" });
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("collegeAdminService.uploadDocumentBinary", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe("collegeAdminService automatic FAQ drafts", () => {
    beforeEach(() => {
      vi.clearAllMocks();
    });

    it("loads candidates and submits only the selected server-issued question key", async () => {
      mockFetch
        .mockResolvedValueOnce(
          makeFetchResponse({
            success: true,
            message: "Candidates loaded",
            data: [{
              question_key: "a".repeat(64),
              question_text: "When do admissions open?",
              answer_text: "Admissions open in January.",
              occurrence_count: 3,
              evidence_chunk_ids: ["evidence-1"],
              source_citations: [{ title: "Admissions" }],
              last_answered_at: new Date().toISOString(),
            }],
          }),
        )
        .mockResolvedValueOnce(
          makeFetchResponse({
            success: true,
            message: "Draft created",
            data: { id: "draft-1", status: "PENDING_REVIEW", is_active: false },
          }, 201),
        );

      const candidates = await collegeAdminService.getAutoFaqCandidates();
      expect(candidates.success).toBe(true);
      expect(mockFetch.mock.calls[0][0]).toContain(
        "/college-admin/knowledge/auto-faq-candidates?limit=20",
      );

      await collegeAdminService.createAutoFaqDraft("a".repeat(64));
      const [url, init] = mockFetch.mock.calls[1];
      expect(url).toContain("/college-admin/knowledge/auto-faq-drafts");
      expect(init.method).toBe("POST");
      expect(JSON.parse(init.body as string)).toEqual({ question_key: "a".repeat(64) });
    });
  });

  afterEach(() => {
    vi.clearAllMocks();
  });

  it("sends a multipart/form-data POST to /upload-file and returns document_id on success", async () => {
    // Arrange
    const fakeDocumentId = "doc-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx";
    mockFetch.mockResolvedValueOnce(
      makeFetchResponse({
        success: true,
        message: "Document uploaded successfully.",
        data: {
          id: fakeDocumentId,
          original_filename: "test.pdf",
          processing_status: "QUEUED",
          storage_path: "11111111-1111-1111-1111-111111111111/abc.pdf",
          file_size_bytes: 5,
          checksum_sha256: "a".repeat(64),
          category: "GENERAL",
          created_at: new Date().toISOString(),
          download_url: null,
          total_pages: 0,
          ocr_applied: false,
          extraction_method: null,
          failure_reason: null,
        },
      })
    );

    const pdfFile = makePdfFile("annual-report.pdf");

    // Act
    const result = await collegeAdminService.uploadDocumentBinary(pdfFile, "PROSPECTUS", "Annual report 2026");

    // Assert — the call was made
    expect(mockFetch).toHaveBeenCalledOnce();
    const [calledUrl, calledInit] = mockFetch.mock.calls[0];

    // Must target the binary upload endpoint (full URL contains /upload-file)
    expect(calledUrl).toContain("/college-admin/documents/upload-file");

    // Body must be FormData — not a JSON string
    expect(calledInit.body).toBeInstanceOf(FormData);
    const form = calledInit.body as FormData;
    expect(form.get("file")).toBeInstanceOf(File);
    expect((form.get("file") as File).name).toBe("annual-report.pdf");
    expect(form.get("category")).toBe("PROSPECTUS");
    expect(form.get("description")).toBe("Annual report 2026");

    // Authentication uses the HttpOnly cookie; bearer tokens are never added to JavaScript headers.
    const headers = calledInit.headers as Headers;
    expect(headers.get("Authorization")).toBeNull();
    expect(calledInit.credentials).toBe("include");

    // Must carry the X-College-ID header
    expect(headers.get("X-College-ID")).toBe("11111111-1111-1111-1111-111111111111");

    // Content-Type must NOT be manually set (browser sets multipart boundary automatically)
    expect(headers.get("Content-Type")).toBeNull();

    // Response must report success and expose document_id
    expect(result.success).toBe(true);
    expect(result.data?.id).toBe(fakeDocumentId);
  });

  it("surfaces error state when the server returns a non-200 response — no silent failure", async () => {
    // Arrange: backend returns 422 (e.g. magic-byte validation failure)
    mockFetch.mockResolvedValueOnce(
      makeFetchResponse(
        { detail: "PDF validation failed: magic bytes not found." },
        422
      )
    );

    const pdfFile = makePdfFile("bad-file.pdf");

    // Act
    const result = await collegeAdminService.uploadDocumentBinary(pdfFile);

    // Assert — error must be exposed, success must be false
    expect(result.success).toBe(false);
    expect(result.error).toBeTruthy();
    expect(result.error).toContain("PDF validation failed");
    expect(result.data).toBeUndefined();
  });

  it("surfaces error state on network failure — no silent failure", async () => {
    // Arrange: fetch throws a network error (no connectivity)
    mockFetch.mockRejectedValueOnce(new TypeError("Failed to fetch"));

    const pdfFile = makePdfFile("network-fail.pdf");

    // Act
    const result = await collegeAdminService.uploadDocumentBinary(pdfFile);

    // Assert — error must be surfaced
    expect(result.success).toBe(false);
    expect(result.error).toBeTruthy();
    expect(result.data).toBeUndefined();
  });
});

describe("collegeAdminService.getSupportTickets", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("sends the backend's supported status_filter parameter", async () => {
    mockFetch.mockResolvedValueOnce(
      makeFetchResponse({ success: true, message: "Loaded", data: [] }),
    );

    await collegeAdminService.getSupportTickets("ACTIVE");

    expect(String(mockFetch.mock.calls[0][0])).toContain("/support/tickets?status_filter=ACTIVE");
  });
});

describe("collegeAdminService onboarding persistence", () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it("does not report saved or completed when the onboarding API rejects the operation", async () => {
    mockFetch.mockResolvedValue(
      makeFetchResponse({ success: false, detail: "Service unavailable" }, 503)
    );

    const progress = await collegeAdminService.updateOnboardingProgress({ current_step: 2 });
    const completion = await collegeAdminService.completeOnboarding();

    expect(progress.success).toBe(false);
    expect(completion.success).toBe(false);
    expect(mockFetch).toHaveBeenCalledTimes(2);
  });
});

describe("collegeAdminService.getIntentAnalytics", () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it("requests only the selected tenant's aggregate intent endpoint for the requested period", async () => {
    mockFetch.mockResolvedValueOnce(
      makeFetchResponse({
        success: true,
        message: "College intent analytics loaded",
        data: {
          college_id: "11111111-1111-1111-1111-111111111111",
          time_range: "7D",
          total_questions: 2,
          categories: [
            { intent: "FEES", question_count: 1, percentage: 50 },
            { intent: "OTHER", question_count: 1, percentage: 50 },
          ],
        },
      })
    );

    const result = await collegeAdminService.getIntentAnalytics("7D");

    expect(mockFetch).toHaveBeenCalledOnce();
    expect(mockFetch.mock.calls[0][0]).toContain(
      "/analytics/college/intents?time_range=7D"
    );
    expect(result.success).toBe(true);
    expect(result.data?.total_questions).toBe(2);
  });
});

describe("collegeAdminService feedback review queue", () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it("loads the selected tenant's negative feedback queue", async () => {
    mockFetch.mockResolvedValueOnce(
      makeFetchResponse({
        success: true,
        message: "Retrieved negative feedback records",
        data: [],
      })
    );

    const result = await collegeAdminService.getFeedbackReviewQueue("OPEN");

    expect(result.success).toBe(true);
    expect(mockFetch).toHaveBeenCalledOnce();
    expect(mockFetch.mock.calls[0][0]).toContain(
      "/college-admin/feedback/review-queue?review_status=OPEN"
    );
    expect((mockFetch.mock.calls[0][1].headers as Headers).get("X-College-ID"))
      .toBe("11111111-1111-1111-1111-111111111111");
  });

  it("submits review status changes to the tenant-scoped review endpoint", async () => {
    mockFetch.mockResolvedValueOnce(
      makeFetchResponse({
        success: true,
        message: "Feedback review updated",
        data: {
          id: "feedback-1",
          review_status: "RESOLVED",
          reviewed_at: new Date().toISOString(),
          review_notes: null,
        },
      })
    );

    const result = await collegeAdminService.updateFeedbackReview("feedback-1", "RESOLVED");

    expect(result.success).toBe(true);
    expect(mockFetch.mock.calls[0][0]).toContain(
      "/college-admin/feedback/feedback-1/review"
    );
    expect(mockFetch.mock.calls[0][1].method).toBe("PATCH");
    expect(JSON.parse(mockFetch.mock.calls[0][1].body as string)).toEqual({
      status: "RESOLVED",
    });
  });

  describe("collegeAdminService unanswered question rankings", () => {
    beforeEach(() => { vi.clearAllMocks(); });

    it("requests a bounded tenant-scoped set for the top-question ranking", async () => {
      mockFetch.mockResolvedValueOnce(
        makeFetchResponse({
          success: true,
          message: "Retrieved unanswered question reviews",
          data: [],
        })
      );

      const result = await collegeAdminService.getUnansweredQuestionReviews(undefined, 200);

      expect(result.success).toBe(true);
      expect(mockFetch).toHaveBeenCalledOnce();
      expect(mockFetch.mock.calls[0][0]).toContain(
        "/college-admin/unanswered-questions?limit=200"
      );
      expect((mockFetch.mock.calls[0][1].headers as Headers).get("X-College-ID"))
        .toBe("11111111-1111-1111-1111-111111111111");
    });
  });
});
