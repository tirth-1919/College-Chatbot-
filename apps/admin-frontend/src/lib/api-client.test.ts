import { beforeEach, describe, expect, it, vi } from "vitest";
import { adminApiRequest } from "@/lib/api-client";

const storage = new Map<string, string>();
const localStorageMock = {
  getItem: (key: string) => storage.get(key) ?? null,
  setItem: (key: string, value: string) => storage.set(key, value),
  removeItem: (key: string) => storage.delete(key),
  clear: () => storage.clear(),
};

describe("adminApiRequest cookie session", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    storage.clear();
    vi.stubGlobal("localStorage", localStorageMock);
  });

  it("sends credentialed requests and does not send bearer credentials", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({ success: true, data: [] }),
    });
    vi.stubGlobal("fetch", fetchMock);
    localStorage.setItem("admin_session_active", "1");

    await adminApiRequest("/users?limit=50");

    const [, options] = fetchMock.mock.calls[0];
    expect(options.credentials).toBe("include");
    expect(new Headers(options.headers).has("Authorization")).toBe(false);
  });

  it("refreshes an expired cookie session and retries the original request", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: false,
        status: 401,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({ detail: "Expired access token" }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 204,
        headers: new Headers({ "X-CSRF-Token": "csrf-value" }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({ success: true, data: { user_id: "restored-user" } }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 204,
        headers: new Headers({ "X-CSRF-Token": "csrf-value" }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({ success: true, data: [] }),
      });
    vi.stubGlobal("fetch", fetchMock);
    localStorage.setItem("admin_session_active", "1");

    const result = await adminApiRequest("/users?limit=50");

    expect(result.success).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(5);
    expect(fetchMock.mock.calls[2][0]).toContain("/auth/refresh");
    expect(fetchMock.mock.calls[2][1].credentials).toBe("include");
    expect(fetchMock.mock.calls[4][1].credentials).toBe("include");
  });

  it("preserves authorization errors and their request IDs", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: false,
      status: 403,
      headers: new Headers({
        "content-type": "application/json",
        "X-Request-ID": "req-safe-123",
      }),
      json: async () => ({ detail: "College assignment does not permit this request." }),
    }));

    const result = await adminApiRequest("/college-admin/dashboard", {
      forceFresh: true,
    });

    expect(result).toEqual({
      success: false,
      error: "College assignment does not permit this request. (Request ID: req-safe-123)",
      status: 403,
      requestId: "req-safe-123",
    });
  });
});
