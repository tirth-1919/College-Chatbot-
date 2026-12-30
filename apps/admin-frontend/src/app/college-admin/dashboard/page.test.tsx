import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/services/college-admin-service", () => ({
  collegeAdminService: {
    getCachedDashboard: vi.fn(() => null),
    getDashboard: vi.fn(),
  },
}));

import CollegeAdminDashboardPage from "./page";
import { collegeAdminService } from "@/services/college-admin-service";

function dashboard(queries = 1, ratings: number | null = 4.5) {
  return {
    college: { name: "AIT", official_domain: "aitindia.in", status: "APPROVED" },
    stats: {
      total_website_sources: 2,
      total_crawled_pages: 12,
      stale_pages_count: 1,
      stale_knowledge_chunks_count: 2,
      total_documents: 3,
      pending_reviews: 4,
      approved_chunks: 5,
      published_chunks: 6,
      failed_chunks: 7,
      total_queries: queries,
      recent_crawls_count: 8,
      recent_documents_count: 3,
      satisfaction_score: ratings,
      rating_count: ratings === null ? 0 : 2,
      open_tickets_count: 9,
      last_website_verification_at: null,
    },
    recent_crawl_jobs: [],
    recent_documents: [],
    recent_pending_reviews: [],
    recent_tickets: [],
  };
}

describe("college admin dashboard cards", () => {
  let container: HTMLDivElement;
  let root: Root;
  let poll: (() => void) | undefined;

  beforeEach(() => {
    vi.clearAllMocks();
    poll = undefined;
    vi.spyOn(window, "setInterval").mockImplementation((handler) => {
      if (typeof handler === "function") poll = handler as () => void;
      return 1 as unknown as ReturnType<typeof window.setInterval>;
    });
    vi.spyOn(window, "clearInterval").mockImplementation(() => undefined);
    vi.mocked(collegeAdminService.getDashboard).mockResolvedValue({
      success: true,
      data: dashboard() as never,
    });
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    if (root) act(() => root.unmount());
    container.remove();
    vi.restoreAllMocks();
  });

  it("renders all twelve real metric cards and routes status cards to filtered modules", async () => {
    await act(async () => root.render(<CollegeAdminDashboardPage />));

    const titles = [
      "Website Sources", "Crawled Pages", "Stale Web Pages", "Stale Knowledge",
      "Uploaded Documents", "Pending Chunks", "Approved Chunks", "Published Chunks",
      "Failed Chunks", "Student Questions", "Escalated Tickets", "Student Rating",
    ];
    for (const title of titles) expect(container.textContent).toContain(title);
    expect(container.querySelector('a[href="/college-admin/knowledge?status=APPROVED"]')).toBeTruthy();
    expect(container.querySelector('a[href="/college-admin/knowledge?status=PUBLISHED"]')).toBeTruthy();
    expect(container.querySelector('a[href="/college-admin/knowledge?status=FAILED"]')).toBeTruthy();
    expect(container.querySelector('a[href="/college-admin/crawler?filter=stale"]')).toBeTruthy();
    expect(container.querySelector('a[href="/college-admin/support?status=ACTIVE"]')).toBeTruthy();
    expect(container.textContent).not.toContain("+22% this week");
    expect(container.textContent).toContain("2 valid ratings · last 30 days");
    expect(container.textContent).toContain("Live · checking every 15 seconds");
  });

  it("reconciles missed updates on its tenant-scoped polling cycle", async () => {
    vi.mocked(collegeAdminService.getDashboard)
      .mockResolvedValueOnce({ success: true, data: dashboard(1) as never })
      .mockResolvedValueOnce({ success: true, data: dashboard(2) as never });

    await act(async () => root.render(<CollegeAdminDashboardPage />));
    expect(container.textContent).toContain("Persisted student questions · last 30 days");
    expect(poll).toBeTypeOf("function");

    await act(async () => {
      poll?.();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("Live · checking every 15 seconds");
    expect(collegeAdminService.getDashboard).toHaveBeenCalledTimes(2);
  });

  it("shows a real no-ratings state rather than an invented score", async () => {
    vi.mocked(collegeAdminService.getDashboard).mockResolvedValue({
      success: true,
      data: dashboard(0, null) as never,
    });

    await act(async () => root.render(<CollegeAdminDashboardPage />));

    expect(container.textContent).toContain("No ratings");
    expect(container.textContent).toContain("0 valid ratings · last 30 days");
  });
});
