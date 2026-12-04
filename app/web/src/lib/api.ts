export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** Backend limit for the `q` parameter of /api/search, /api/fsrs/*, /api/toacs/next. */
export const SEARCH_QUERY_MAX = 200;

/**
 * Turn a FastAPI `detail` payload into readable text.
 * Validation errors arrive as an array of { loc, msg, type }; other errors as a plain string.
 */
export function formatApiDetail(detail: unknown): string | null {
  if (detail === null || detail === undefined) return null;
  if (typeof detail === "string") return detail.trim() || null;
  if (Array.isArray(detail)) {
    const parts: string[] = [];
    for (const entry of detail) {
      if (typeof entry === "string") {
        if (entry.trim()) parts.push(entry.trim());
        continue;
      }
      if (entry && typeof entry === "object") {
        const rec = entry as { loc?: unknown; msg?: unknown };
        const msg = typeof rec.msg === "string" ? rec.msg : "";
        const loc = Array.isArray(rec.loc)
          ? rec.loc
              .filter((p) => p !== "body" && p !== "query" && p !== "path")
              .map((p) => String(p))
              .join(".")
          : "";
        if (msg) parts.push(loc ? `${loc}: ${msg}` : msg);
        else parts.push(JSON.stringify(entry));
      }
    }
    return parts.length > 0 ? parts.join("; ") : null;
  }
  if (typeof detail === "object") {
    const rec = detail as { msg?: unknown; message?: unknown };
    if (typeof rec.msg === "string" && rec.msg) return rec.msg;
    if (typeof rec.message === "string" && rec.message) return rec.message;
    return JSON.stringify(detail);
  }
  return String(detail);
}

type UnauthorizedListener = () => void;
const unauthorizedListeners = new Set<UnauthorizedListener>();

/** Subscribe to "session expired" (HTTP 401 on any authenticated call). Returns an unsubscribe function. */
export function onUnauthorized(listener: UnauthorizedListener): () => void {
  unauthorizedListeners.add(listener);
  return () => {
    unauthorizedListeners.delete(listener);
  };
}

export function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === "AbortError";
}

export function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message) return err.message;
  return fallback;
}

async function buildApiError(res: Response, path: string): Promise<ApiError> {
  let msg = "";
  try {
    const body: unknown = await res.json();
    if (body && typeof body === "object" && "detail" in body) {
      msg = formatApiDetail((body as { detail: unknown }).detail) || "";
    }
  } catch {
    /* non-JSON error body */
  }
  // A wrong password on the login form is also a 401, but it is not an expired session.
  const isLoginAttempt = path.startsWith("/api/auth/login");
  if (res.status === 401 && !isLoginAttempt) {
    unauthorizedListeners.forEach((fn) => fn());
    return new ApiError(401, "Your session has expired. Please sign in again.");
  }
  return new ApiError(res.status, msg || res.statusText || `Request failed (HTTP ${res.status}).`);
}

async function doFetch(path: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(path, {
      credentials: "include",
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers || {}),
      },
    });
  } catch (err) {
    if (isAbortError(err)) throw err;
    throw new ApiError(0, "Network error: the server could not be reached. Check your connection and retry.");
  }
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await doFetch(path, init);
  if (!res.ok) throw await buildApiError(res, path);
  try {
    return (await res.json()) as T;
  } catch {
    throw new ApiError(res.status, "The server returned an unreadable response.");
  }
}

/** Fetch a file with the session cookie and save it under an explicit name; throws ApiError on failure. */
export async function apiDownload(path: string, filename: string): Promise<void> {
  const res = await doFetch(path);
  if (!res.ok) throw await buildApiError(res, path);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.rel = "noopener";
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export function tierBadgeClass(tier: number): string {
  if (tier === 1) return "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30";
  if (tier === 2) return "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30";
  return "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/30";
}

export function formatIntervalDays(days: number): string {
  if (days <= 0) return "10m";
  if (days === 1) return "1d";
  if (days >= 30) return `${Math.round(days / 30)}mo`;
  return `${days}d`;
}
