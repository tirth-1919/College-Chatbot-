"use client";

import { useState, useEffect } from "react";
import { AdminUser, AdminAuthState } from "@/types/admin";
import { adminApiRequest } from "@/lib/api-client";

export function useAdminAuth() {
  const [state, setState] = useState<AdminAuthState>({
    admin: null,
    token: null,
    isAuthenticated: false,
    isLoading: true,
  });

  useEffect(() => {
    let cancelled = false;
    let requestVersion = 0;

    const verifySession = async (token: string) => {
      const version = ++requestVersion;
      setState({ admin: null, token, isAuthenticated: true, isLoading: true });
      let res;
      try {
        res = await adminApiRequest<AdminUser>("/auth/me");
      } catch {
        if (!cancelled && version === requestVersion) {
          setState({ admin: null, token: null, isAuthenticated: false, isLoading: false });
        }
        return;
      }
      if (cancelled || version !== requestVersion) return;
      const latestToken = localStorage.getItem("admin_session_active");
      if (latestToken !== token) return;

      if (res.success && res.data && (res.data.role === "COLLEGE_ADMIN" || res.data.role === "SUPER_ADMIN")) {
        setState({ admin: res.data, token, isAuthenticated: true, isLoading: false });
        return;
      }

      const isNetworkError = res.error?.includes("Failed to reach") ||
        res.error?.includes("fetch") ||
        res.error?.includes("Network");
      if (!isNetworkError) {
        localStorage.removeItem("admin_session_active");
        localStorage.removeItem("admin_refresh_token");
        localStorage.removeItem("admin_college_id");
        localStorage.removeItem("admin_user");
      }
      setState({ admin: null, token: null, isAuthenticated: false, isLoading: false });
    };

    // A session marker is only a hint; the profile and permissions are loaded
    // from the backend on every tab and after cross-tab session changes.
    const syncSessionFromStorage = () => {
      const token = localStorage.getItem("admin_session_active");
      if (!token) {
        requestVersion += 1;
        setState({ admin: null, token: null, isAuthenticated: false, isLoading: false });
        return;
      }
      void verifySession(token);
    };
    const handleStorageChange = (event: StorageEvent) => {
      if (event.key === "admin_session_active") {
        syncSessionFromStorage();
      }
    };
    window.addEventListener("storage", handleStorageChange);
    syncSessionFromStorage();

    return () => {
      cancelled = true;
      requestVersion += 1;
      window.removeEventListener("storage", handleStorageChange);
    };
  }, []);

  const logout = async () => {
    await adminApiRequest<boolean>("/auth/logout", { method: "POST", bypassCache: true });
    localStorage.removeItem("admin_session_active");
    localStorage.removeItem("admin_refresh_token");
    localStorage.removeItem("admin_college_id");
    localStorage.removeItem("admin_user");
    localStorage.removeItem("csrf_token");
    setState({ admin: null, token: null, isAuthenticated: false, isLoading: false });
    window.location.href = "/login";
  };

  return { ...state, logout };
}

