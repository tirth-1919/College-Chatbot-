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

let refreshInFlight: Promise<string | null> | null = null;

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

async function refreshAccessToken(): Promise<string | null> {
  if (refreshInFlight) return refreshInFlight;

  refreshInFlight = (async () => {
    try {
      const csrf = await getCsrfToken();
      const response = await fetch(`${getApiBase()}/auth/refresh`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      });
      const payload = await response.json();
      const data = payload?.data;
      if (!response.ok || !data?.user_id) return null;

      localStorage.setItem("admin_session_active", "1");
      return "cookie-session";
    } catch {
      return null;
    }
  })();

  try {
    return await refreshInFlight;
  } finally {
    refreshInFlight = null;
  }
}

export interface AdminApiRequestOptions extends RequestInit {
  bypassCache?: boolean;
  forceFresh?: boolean;
}

export interface AdminApiResult<T> {
  success: boolean;
  message?: string;
  data?: T;
  error?: string;
  status?: number;
  requestId?: string;
}

interface CacheEntry<T> {
  data: { success: boolean; message?: string; data?: T; error?: string };
  timestamp: number;
}

const adminCache = new Map<string, CacheEntry<unknown>>();
const adminInFlight = new Map<string, Promise<AdminApiResult<unknown>>>();
const CACHE_FRESH_TTL_MS = 60000; // 60s fresh window for instant admin click-throughs

export function getAdminCacheKey(endpoint: string): string {
  const token = typeof window !== "undefined" ? localStorage.getItem("admin_session_active") : null;
  const collegeId = typeof window !== "undefined" ? localStorage.getItem("admin_college_id") : null;
  return `${token ? token.slice(-8) : "anon"}:${collegeId || "global"}:${endpoint}`;
}

export function getCachedAdminData<T>(endpoint: string): T | null {
  const isTest = typeof process !== "undefined" && process.env?.NODE_ENV === "test";
  if (isTest) return null;
  const cacheKey = getAdminCacheKey(endpoint);
  const entry = adminCache.get(cacheKey);
  if (entry && entry.data?.success && entry.data.data !== undefined) {
    return entry.data.data as T;
  }
  return null;
}

export function invalidateAdminCache(pattern?: string) {
  if (!pattern) {
    adminCache.clear();
    return;
  }
  adminCache.forEach((_, key) => {
    if (key.includes(pattern)) {
      adminCache.delete(key);
    }
  });
}

export async function prefetchAdminApi<T>(endpoint: string, options: AdminApiRequestOptions = {}): Promise<void> {
  const cacheKey = getAdminCacheKey(endpoint);
  const entry = adminCache.get(cacheKey);
  if (entry && Date.now() - entry.timestamp < CACHE_FRESH_TTL_MS) return;
  if (adminInFlight.has(cacheKey)) return;
  try {
    await adminApiRequest<T>(endpoint, options);
  } catch {
    // Ignore prefetch errors
  }
}

export async function adminApiRequest<T>(
  endpoint: string,
  options: AdminApiRequestOptions = {}
): Promise<AdminApiResult<T>> {
  const method = (options.method || "GET").toUpperCase();
  const isGet = method === "GET";
  const cacheKey = getAdminCacheKey(endpoint);
  const isTest = typeof process !== "undefined" && process.env?.NODE_ENV === "test";
  const isCacheable = isGet && !endpoint.startsWith("/auth/") && !options.bypassCache && !options.forceFresh && !isTest;

  // 1. Instant Cache Retrieval for GET requests
  if (isCacheable) {
    const cached = adminCache.get(cacheKey);
    if (cached) {
      // Revalidate in background if stale
      if (Date.now() - cached.timestamp > CACHE_FRESH_TTL_MS && !adminInFlight.has(cacheKey)) {
        rawAdminApiRequest<T>(endpoint, options)
          .then((fresh) => {
            if (fresh.success && fresh.data) {
              adminCache.set(cacheKey, { data: fresh, timestamp: Date.now() });
            }
          })
          .catch(() => {});
      }
      return cached.data as AdminApiResult<T>;
    }
  }

  // 2. In-flight request deduplication
  if (isCacheable && adminInFlight.has(cacheKey)) {
    return adminInFlight.get(cacheKey)! as Promise<AdminApiResult<T>>;
  }

  const promise = (async () => {
    try {
      const result = await rawAdminApiRequest<T>(endpoint, options);
      if (isCacheable && result.success && result.data) {
        adminCache.set(cacheKey, { data: result, timestamp: Date.now() });
      } else if (!isGet && result.success) {
        // Mutation invalidated related endpoints
        const prefix = endpoint.split("/")[1] || "";
        if (prefix) invalidateAdminCache(prefix);
      }
      return result;
    } finally {
      if (isCacheable) {
        adminInFlight.delete(cacheKey);
      }
    }
  })();

  if (isCacheable) {
    adminInFlight.set(cacheKey, promise);
  }

  return promise;
}

async function rawAdminApiRequest<T>(
  endpoint: string,
  options: AdminApiRequestOptions = {}
): Promise<AdminApiResult<T>> {
  const token = typeof window !== "undefined" ? localStorage.getItem("admin_session_active") : null;
  const collegeId = typeof window !== "undefined" ? localStorage.getItem("admin_college_id") : null;

  const isFormData = typeof FormData !== "undefined" && options.body instanceof FormData;
  const headers = new Headers(options.headers);
  if (!isFormData && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  if (collegeId) {
    headers.set("X-College-ID", collegeId);
  }

  const isAuthExchange = ["/auth/login", "/auth/register", "/auth/refresh"].includes(endpoint.split("?")[0]);
  const makeRequest = () => {
    const requestHeaders = new Headers(headers);
    requestHeaders.delete("Authorization");
    return fetch(`${getApiBase()}${endpoint}`, { ...options, headers: requestHeaders, credentials: "include" });
  };

  try {
    if (!["GET", "HEAD", "OPTIONS"].includes((options.method || "GET").toUpperCase()) && !isCsrfExemptEndpoint(endpoint)) {
      headers.set("X-CSRF-Token", await getCsrfToken());
    }
    let res = await makeRequest();
    if (res.status === 401 && token && !isAuthExchange && typeof window !== "undefined") {
      const refreshedToken = await refreshAccessToken();
      if (refreshedToken) {
        headers.set("X-CSRF-Token", await getCsrfToken());
        res = await makeRequest();
      } else if (localStorage.getItem("admin_session_active") === token) {
        // Do not let a delayed request from an older tab erase a newer login.
        localStorage.removeItem("admin_session_active");
        localStorage.removeItem("admin_refresh_token");
        localStorage.removeItem("admin_college_id");
        localStorage.removeItem("admin_user");
      }
    }

    const contentType =
      typeof res.headers?.get === "function"
        ? res.headers.get("content-type") || ""
        : "";
    let data: unknown;
    if (typeof res.json === "function" && (contentType.includes("application/json") || typeof res.text !== "function")) {
      data = await res.json();
    } else if (typeof res.text === "function") {
      const text = await res.text();
      data = text ? { message: text } : null;
    } else if (typeof res.json === "function") {
      data = await res.json();
    } else {
      data = null;
    }

    if (!res.ok) {
      const record = isRecord(data) ? data : {};
      const detailValue = record.detail;
      const detail =
        typeof detailValue === "string"
          ? detailValue
          : Array.isArray(detailValue)
            ? detailValue.map(validationMessage).filter(Boolean).join("; ")
            : null;
      const requestId = typeof record.request_id === "string" ? record.request_id : res.headers.get("X-Request-ID") || undefined;
      const fallback = res.status === 404
        ? `API route not found (404): ${getApiBase()}${endpoint}. Make sure the backend API is running.`
        : "An administrative API error occurred.";
      const error = detail || (typeof record.message === "string" ? record.message : null) || (typeof record.error === "string" ? record.error : null) || fallback;
      return {
        success: false,
        error: requestId ? `${error} (Request ID: ${requestId})` : error,
        status: res.status,
        requestId,
      };
    }
    if (!isRecord(data)) {
      return {
        success: false,
        error: "The backend returned an invalid administrative API response.",
      };
    }
    return data as unknown as AdminApiResult<T>;
  } catch (err: unknown) {
    return {
      success: false,
      error: err instanceof Error ? err.message : "Failed to reach backend management API.",
    };
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function validationMessage(value: unknown): string {
  if (!isRecord(value)) return "";
  return typeof value.msg === "string" ? value.msg : "";
}

