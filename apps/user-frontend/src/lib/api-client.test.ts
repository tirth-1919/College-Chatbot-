import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "@/lib/api-client";

describe("apiRequest", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://api.example.test/api/v1");
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("sends tenant and request correlation headers without bearer tokens", async () => {
    localStorage.setItem("selected_college_id", "college-42");
    vi.mocked(fetch).mockResolvedValueOnce(new Response(JSON.stringify({ success: true, data: { ok: true } }), { status: 200 }));

    const result = await apiRequest<{ ok: boolean }>("/health");

    expect(result).toMatchObject({ success: true, data: { ok: true } });
    const [url, request] = vi.mocked(fetch).mock.calls[0];
    const headers = new Headers(request?.headers);
    expect(url).toBe("https://api.example.test/api/v1/health");
    expect(headers.get("X-College-ID")).toBe("college-42");
    expect(headers.get("X-Request-ID")).toBeTruthy();
    expect(headers.get("Authorization")).toBeNull();
    expect(request?.credentials).toBe("include");
  });

  it("returns a structured error envelope for non-2xx responses", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response(JSON.stringify({ detail: "not allowed" }), { status: 403 }));

    await expect(apiRequest("/private")).resolves.toMatchObject({
      success: false,
      error: "not allowed",
      status: 403,
    });
  });
});
