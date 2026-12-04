import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "@/lib/api-client";
import { collegeService } from "./college-service";

vi.mock("@/lib/api-client", () => ({
  apiRequest: vi.fn(),
}));

describe("collegeService.getColleges", () => {
  beforeEach(() => {
    vi.mocked(apiRequest).mockResolvedValue({ success: true, data: [] });
  });

  it("only requests the public approved-college directory", async () => {
    await collegeService.getColleges();

    expect(apiRequest).toHaveBeenCalledWith("/colleges");
  });
});
