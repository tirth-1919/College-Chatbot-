import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { adminApiRequest } from "../apps/admin-frontend/src/lib/api-client";
import { apiRequest as userApiRequest } from "../apps/user-frontend/src/lib/api-client";

const csrfToken = "server-issued-csrf-token";
const fetchMock = vi.fn();
const originalApiUrl = process.env.NEXT_PUBLIC_API_URL;
const storage = new Map<string, string>();
const mockStorage = {
  getItem: (key: string) => storage.get(key) ?? null,
  setItem: (key: string, value: string) => storage.set(key, value),
  removeItem: (key: string) => storage.delete(key),
  clear: () => storage.clear(),
};

function jsonResponse(data: unknown, headers: HeadersInit = {}) {
  return {
    ok: true,
    status: 200,
    headers: new Headers({ "content-type": "application/json", ...Object.fromEntries(new Headers(headers)) }),
    json: async () => data,
  };
}

describe("frontend CSRF transport", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockStorage.clear();
    vi.stubGlobal("localStorage", mockStorage);
    document.cookie = "csrf_token=stale-frontend-cookie; path=/";
    process.env.NEXT_PUBLIC_API_URL = "https://api.example.test/api/v1";
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    if (originalApiUrl === undefined) {
      delete process.env.NEXT_PUBLIC_API_URL;
    } else {
      process.env.NEXT_PUBLIC_API_URL = originalApiUrl;
    }
    vi.unstubAllGlobals();
  });

  it("bootstraps the API-host CSRF cookie for user unsafe requests", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/auth/csrf")) {
        return jsonResponse(null, { "X-CSRF-Token": csrfToken });
      }
      return jsonResponse({ success: true, data: true });
    });

    const result = await userApiRequest<boolean>("/profile", {
      method: "POST",
      body: JSON.stringify({}),
    });

    expect(result.success).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const [bootstrapUrl, bootstrapOptions] = fetchMock.mock.calls[0];
    expect(bootstrapUrl).toBe("https://api.example.test/api/v1/auth/csrf");
    expect(bootstrapOptions.credentials).toBe("include");
    const [requestUrl, requestOptions] = fetchMock.mock.calls[1];
    expect(requestUrl).toBe("https://api.example.test/api/v1/profile");
    expect(requestOptions.credentials).toBe("include");
    expect(new Headers(requestOptions.headers).get("X-CSRF-Token")).toBe(csrfToken);
  });

  it("does not require a readable CSRF cookie to log a user in", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ success: true, data: { user_id: "user-id", role: "STUDENT" } }),
    );

    const result = await userApiRequest("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email: "user@example.test", password: "example" }),
    });

    expect(result.success).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][1].credentials).toBe("include");
  });

  it("bootstraps the API-host CSRF cookie for admin unsafe requests", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/auth/csrf")) {
        return jsonResponse(null, { "X-CSRF-Token": csrfToken });
      }
      return jsonResponse({ success: true, data: true });
    });

    const result = await adminApiRequest<boolean>("/auth/logout", {
      method: "POST",
      bypassCache: true,
    });

    expect(result.success).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const [, bootstrapOptions] = fetchMock.mock.calls[0];
    expect(bootstrapOptions.credentials).toBe("include");
    const [, requestOptions] = fetchMock.mock.calls[1];
    expect(requestOptions.credentials).toBe("include");
    expect(new Headers(requestOptions.headers).get("X-CSRF-Token")).toBe(csrfToken);
  });

  it("does not require a readable CSRF cookie to log an admin in", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ success: true, data: { user_id: "admin-id", role: "COLLEGE_ADMIN" } }),
    );

    const result = await adminApiRequest("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email: "admin@example.test", password: "example" }),
    });

    expect(result.success).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][1].credentials).toBe("include");
  });
});
