import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "@/lib/api-client";
import { AUTH_SESSION_INVALID_KEY } from "@/lib/auth-session";
import { useAuth } from "@/hooks/use-auth";

vi.mock("@/lib/api-client", () => ({ apiRequest: vi.fn() }));

const user = {
  id: "user-1",
  email: "student@example.test",
  full_name: "Test Student",
  role: "STUDENT" as const,
  is_verified: true,
  is_active: true,
};

describe("useAuth", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.mocked(apiRequest).mockReset();
  });

  it("starts unauthenticated and clears legacy token storage without a session", async () => {
    localStorage.setItem("auth_token", "legacy-token");
    const { result } = renderHook(() => useAuth());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.isAuthenticated).toBe(false);
    expect(localStorage.getItem("auth_token")).toBeNull();
    expect(apiRequest).not.toHaveBeenCalled();
  });

  it("verifies an active session with the server before exposing the user", async () => {
    localStorage.setItem("auth_session_active", "opaque-ui-session");
    vi.mocked(apiRequest).mockResolvedValueOnce({ success: true, data: user });

    const { result } = renderHook(() => useAuth());
    await waitFor(() => expect(result.current.user).toEqual(user));

    expect(result.current.isAuthenticated).toBe(true);
    expect(result.current.token).toBe("opaque-ui-session");
    expect(apiRequest).toHaveBeenCalledWith("/auth/me");
  });

  it("invalidates a server-rejected session", async () => {
    localStorage.setItem("auth_session_active", "expired-session");
    vi.mocked(apiRequest).mockResolvedValueOnce({ success: false, status: 401 });

    const { result } = renderHook(() => useAuth());
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(result.current.isAuthenticated).toBe(false);
    expect(localStorage.getItem(AUTH_SESSION_INVALID_KEY)).toBe("true");
  });

  it("re-verifies after the auth session is updated", async () => {
    localStorage.setItem("auth_session_active", "session-1");
    vi.mocked(apiRequest)
      .mockResolvedValueOnce({ success: true, data: user })
      .mockResolvedValueOnce({ success: true, data: { ...user, full_name: "Updated Student" } });

    const { result } = renderHook(() => useAuth());
    await waitFor(() => expect(result.current.user?.full_name).toBe("Test Student"));
    await act(async () => window.dispatchEvent(new Event("auth-session-updated")));
    await waitFor(() => expect(result.current.user?.full_name).toBe("Updated Student"));
    expect(apiRequest).toHaveBeenCalledTimes(2);
  });
});
