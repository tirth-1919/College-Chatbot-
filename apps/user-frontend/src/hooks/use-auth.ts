"use client";

import { useState, useEffect } from "react";
import { User, AuthState } from "@/types/auth";
import { apiRequest } from "@/lib/api-client";
import {
  AUTH_SESSION_INVALID_KEY,
  clearAuthSession,
  markAuthSessionInvalid,
} from "@/lib/auth-session";

export function useAuth() {
  const [state, setState] = useState<AuthState>({
    user: null,
    token: null,
    isAuthenticated: false,
    isLoading: true,
  });

  useEffect(() => {
    let active = true;
    let requestVersion = 0;

    const handleInvalidSession = () => {
      requestVersion += 1;
      setState({ user: null, token: null, isAuthenticated: false, isLoading: false });
    };

    const verifySession = async (token: string) => {
      const version = ++requestVersion;
      setState({ user: null, token, isAuthenticated: true, isLoading: true });
      let res;
      try {
        res = await apiRequest<User>("/auth/me");
      } catch {
        if (active && version === requestVersion) {
          setState({ user: null, token: null, isAuthenticated: false, isLoading: false });
        }
        return;
      }
      if (
        !active ||
        version !== requestVersion ||
        localStorage.getItem("auth_session_active") !== token
      ) return;

      if (res.success && res.data) {
        setState({ user: res.data, token, isAuthenticated: true, isLoading: false });
      } else if (res.status === 401 || res.status === 403) {
        markAuthSessionInvalid();
        handleInvalidSession();
      } else {
        setState({ user: null, token: null, isAuthenticated: false, isLoading: false });
      }
    };

    const handleUpdatedSession = () => {
      const currentToken = localStorage.getItem("auth_session_active");
      if (!currentToken || localStorage.getItem(AUTH_SESSION_INVALID_KEY)) {
        handleInvalidSession();
        return;
      }
      void verifySession(currentToken);
    };
    window.addEventListener("auth-session-invalid", handleInvalidSession);
    window.addEventListener("auth-session-updated", handleUpdatedSession);

    const token = localStorage.getItem("auth_session_active");
    if (!token || localStorage.getItem(AUTH_SESSION_INVALID_KEY)) {
      localStorage.removeItem("auth_token");
      localStorage.removeItem("refresh_token");
      localStorage.removeItem("user_profile");
      setState({ user: null, token: null, isAuthenticated: false, isLoading: false });
      return () => {
        active = false;
        window.removeEventListener("auth-session-invalid", handleInvalidSession);
        window.removeEventListener("auth-session-updated", handleUpdatedSession);
      };
    }

    localStorage.removeItem("user_profile");
    void verifySession(token);

    return () => {
      active = false;
      window.removeEventListener("auth-session-invalid", handleInvalidSession);
      window.removeEventListener("auth-session-updated", handleUpdatedSession);
    };
  }, []);

  const logout = async () => {
    await apiRequest<boolean>("/auth/logout", { method: "POST" });
    clearAuthSession();
    setState({ user: null, token: null, isAuthenticated: false, isLoading: false });
    window.location.href = "/login";
  };

  return { ...state, logout };
}

