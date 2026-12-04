import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "@/lib/api-client";
import { authService } from "./auth-service";

vi.mock("@/lib/api-client", () => ({
  apiRequest: vi.fn(),
}));

describe("authService.register", () => {
  beforeEach(() => {
    vi.mocked(apiRequest).mockResolvedValue({
      success: true,
      data: { user_id: "student-id", email: "student@example.test" },
    });
  });

  it("sends the backend registration fields without confirmation data", async () => {
    const payload = {
      email: "student@example.test",
      password: "Matching-Pass-42",
      full_name: "Student",
      role: "STUDENT",
    };

    await authService.register(payload);

    expect(apiRequest).toHaveBeenCalledWith("/auth/register", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  });
});
