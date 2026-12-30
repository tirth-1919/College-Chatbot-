import {
  AUTH_SESSION_INVALID_KEY,
  AuthSessionTokens,
  markAuthSessionInvalid,
  persistAuthSession,
} from "@/lib/auth-session";

export function getApiBase(): string {
  const envUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";
  if (typeof window !== "undefined" && window.location.hostname === "127.0.0.1") {
    return envUrl.replace("localhost", "127.0.0.1");
  }
  return envUrl;
}

export function resolveApiAssetUrl(value?: string | null): string | undefined {
  if (!value) return undefined;
  if (/^https?:\/\//i.test(value)) return value;
  const base = getApiBase();
  if (value.startsWith("/api/v1/")) return `${base}${value.slice("/api/v1".length)}`;
  try {
    return new URL(value, base).toString();
  } catch {
    return value;
  }
}

let refreshInFlight: Promise<boolean> | null = null;

function isAuthEndpoint(endpoint: string): boolean {
  const path = endpoint.split("?")[0];
  return path === "/auth/login" || path === "/auth/register" || path === "/auth/refresh";
}

function isCsrfExemptEndpoint(endpoint: string): boolean {
  const path = endpoint.split("?")[0];
  return path === "/auth/login" || path === "/auth/register";
}

async function getCsrfToken(): Promise<string> {
  const response = await fetch(`${getApiBase()}/auth/csrf`, {
    method: "GET",
    credentials: "include",
  });
  const token = response.headers.get("X-CSRF-Token");
  if (!response.ok || !token) {
    throw new Error("Unable to initialize CSRF protection. Please retry the request.");
  }
  return token;
}

async function refreshAccessToken(): Promise<boolean> {
  if (typeof window === "undefined") return false;
  if (localStorage.getItem(AUTH_SESSION_INVALID_KEY)) return false;

  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      try {
        const csrf = await getCsrfToken();
        const response = await fetch(`${getApiBase()}/auth/refresh`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Request-ID": createRequestId(),
            "X-CSRF-Token": csrf,
          },
          credentials: "include",
        });
        const envelope = await response.json().catch(() => null);
        const tokens = envelope?.data as AuthSessionTokens | undefined;

        if (
          response.ok &&
          envelope?.success === true &&
          typeof tokens?.user_id === "string"
        ) {
          persistAuthSession(tokens);
          return true;
        }

        if (response.status === 401 || response.status === 403 || response.ok) {
          markAuthSessionInvalid();
        }
        return false;
      } catch {
        return false;
      }
    })().finally(() => {
      refreshInFlight = null;
    });
  }

  return refreshInFlight;
}

function createRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (character) => {
    const random = Math.floor(Math.random() * 16);
    const value = character === "x" ? random : (random & 0x3) | 0x8;
    return value.toString(16);
  });
}

export async function apiRequest<T>(
  endpoint: string,
  options: RequestInit = {}
): Promise<{
  success: boolean;
  message?: string;
  data?: T;
  error?: string;
  status?: number;
  requestId?: string;
}> {
  const collegeId = typeof window !== "undefined" ? localStorage.getItem("selected_college_id") : null;
  const publicAuthEndpoint = isAuthEndpoint(endpoint);
  const method = (options.method || "GET").toUpperCase();

  const headers = new Headers(options.headers);
  if (!headers.has("Content-Type")) headers.set("Content-Type", "application/json");

  headers.delete("Authorization");
  if (collegeId && !headers.has("X-College-ID")) {
    headers.set("X-College-ID", collegeId);
  }
  const requestId = headers.get("X-Request-ID") || createRequestId();
  headers.set("X-Request-ID", requestId);

  if (
    typeof window !== "undefined" &&
    !publicAuthEndpoint &&
    localStorage.getItem(AUTH_SESSION_INVALID_KEY)
  ) {
    return {
      success: false,
      error: "Your session is no longer valid. Sign in again before continuing.",
      status: 401,
      requestId,
    };
  }

  try {
    if (!["GET", "HEAD", "OPTIONS"].includes(method) && !isCsrfExemptEndpoint(endpoint)) {
      headers.set("X-CSRF-Token", await getCsrfToken());
    }
    const requestOptions: RequestInit = {
      ...options,
      headers,
      credentials: "include",
    };
    let res = await fetch(`${getApiBase()}${endpoint}`, requestOptions);
    if (res.status === 401 && !publicAuthEndpoint && localStorage.getItem("auth_session_active")) {
      const refreshed = await refreshAccessToken();
      if (refreshed) {
        headers.set("X-CSRF-Token", await getCsrfToken());
        res = await fetch(`${getApiBase()}${endpoint}`, requestOptions);
      }
    }

    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      return {
        success: false,
        error: data.detail || data.message || "An error occurred during the request.",
        status: res.status,
        requestId: data.request_id || res.headers.get("X-Request-ID") || requestId,
      };
    }
    return data;
  } catch (err: unknown) {
    return {
      success: false,
      error: err instanceof Error ? err.message : "Network error. Failed to reach backend API.",
      requestId,
    };
  }
}

