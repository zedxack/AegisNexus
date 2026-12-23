// Same-origin fetch wrapper. Session cookie is HttpOnly (the page never sees it); the CSRF token
// from /auth/me or /auth/login is kept in memory only and sent on every state-changing request.

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly retryAfter: number | null = null,
    readonly body: unknown = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

let csrfToken: string | null = null;
let onUnauthorized: (() => void) | null = null;

export const setCsrf = (t: string | null): void => { csrfToken = t; };
export const setUnauthorizedHandler = (fn: (() => void) | null): void => { onUnauthorized = fn; };

/** FastAPI errors: {detail: "text"} | {detail: {message, ...}} | {detail: [{msg}]}. */
export function errorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map((e) => (e && typeof e === "object" && "msg" in e ? String((e as { msg: unknown }).msg) : "")).filter(Boolean).join("; ") || fallback;
    if (d && typeof d === "object" && "message" in d) return String((d as { message: unknown }).message);
  }
  return fallback;
}

async function send(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const raw = body instanceof Blob; // audio: the browser sends the type of the blob
  if (body !== undefined && !raw) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;
  const res = await fetch(`/api/v1${path}`, {
    method, headers, credentials: "same-origin", signal,
    body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
  });
  if (res.ok) return res;
  let parsed: unknown = null;
  try { parsed = await res.json(); } catch { /* non-JSON error body */ }
  if (res.status === 401 && !path.startsWith("/auth/")) onUnauthorized?.();
  const retry = Number(res.headers.get("Retry-After"));
  throw new ApiError(res.status, errorMessage(parsed, res.statusText || `HTTP ${res.status}`), Number.isFinite(retry) && retry > 0 ? retry : null, parsed);
}

export async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  return (await send("GET", path, undefined, signal)).json() as Promise<T>;
}
export async function getText(path: string, signal?: AbortSignal): Promise<string> {
  return (await send("GET", path, undefined, signal)).text();
}
export async function postJson<T>(path: string, body?: unknown): Promise<T> {
  const res = await send("POST", path, body ?? {});
  return (res.status === 204 ? undefined : await res.json()) as T;
}
export async function putJson<T>(path: string, body: unknown): Promise<T> {
  return (await send("PUT", path, body)).json() as Promise<T>;
}

export async function deleteJson<T>(path: string): Promise<T | undefined> {
  const res = await send("DELETE", path);
  return (res.status === 204 ? undefined : await res.json()) as T | undefined;
}

/** A POST whose response body is read by the caller (the assistant's SSE answer or its voice). */
export function postStream(path: string, body: unknown, signal?: AbortSignal): Promise<Response> {
  return send("POST", path, body, signal);
}
