import { beforeEach, describe, expect, it, vi } from "vitest";

const { adminApiRequestMock } = vi.hoisted(() => ({
  adminApiRequestMock: vi.fn(),
}));

vi.mock("@/lib/api-client", () => ({
  adminApiRequest: adminApiRequestMock,
  getCachedAdminData: vi.fn(() => null),
}));

import { collegeAdminService } from "./college-admin-service";

describe("college admin knowledge reads", () => {
  beforeEach(() => {
    adminApiRequestMock.mockReset();
    adminApiRequestMock.mockResolvedValue({ success: true, data: [] });
  });

  it("bypasses stale dashboard, crawl, document, and knowledge caches", async () => {
    await collegeAdminService.getDashboard();
    await collegeAdminService.getWebsites();
    await collegeAdminService.getCrawlJobs();
    await collegeAdminService.getCrawledPages();
    await collegeAdminService.getDocuments();
    await collegeAdminService.getKnowledge();

    expect(adminApiRequestMock.mock.calls).toEqual([
      ["/college-admin/dashboard", { forceFresh: true }],
      ["/college-admin/websites", { forceFresh: true }],
      ["/college-admin/crawler/jobs", { forceFresh: true }],
      ["/college-admin/crawler/pages?limit=500", { forceFresh: true }],
      ["/college-admin/documents", { forceFresh: true }],
      ["/college-admin/knowledge", { forceFresh: true }],
    ]);
  });

  it("requests knowledge chunks using the selected filter and page offset", async () => {
    await collegeAdminService.getKnowledge({
      status: "PUBLISHED",
      source_type: "PDF",
      limit: 100,
      offset: 100,
    });

    expect(adminApiRequestMock).toHaveBeenCalledWith(
      "/college-admin/knowledge?status_filter=PUBLISHED&source_type=PDF&limit=100&offset=100",
      { forceFresh: true },
    );
  });
});
