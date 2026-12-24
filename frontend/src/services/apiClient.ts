export const AUTH_TOKEN_STORAGE_KEY = "bizcare_auth_token";

export interface BuildAuthHeadersOptions {
  /** Attach `Content-Type: application/json`. Leave false/omitted for FormData uploads. */
  json?: boolean;
  /** Additional headers to merge (e.g. `Accept: text/event-stream`). */
  extraHeaders?: Record<string, string>;
  /** Optional token reader override (defaults to reading `bizcare_auth_token` from localStorage). */
  getToken?: () => string | null;
}

export interface ParseApiErrorOptions {
  /** Prefix each validation reason with its leaf field name (excluding `"body"`). Defaults to `false`. */
  includeFieldName?: boolean;
  /** Separator used when joining multiple `invalid_params` reasons. Defaults to `"; "`. */
  separator?: string;
}

interface InvalidParamItem {
  name?: unknown;
  reason?: unknown;
}

interface ErrorPayload {
  error?: {
    detail?: unknown;
    invalid_params?: unknown;
  };
  invalid_params?: unknown;
  detail?: unknown;
}

function getStoredAuthToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return localStorage.getItem(AUTH_TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

function cleanValidationReason(reason: string): string {
  const trimmed = reason.trim();
  const prefix = "Value error, ";
  if (trimmed.startsWith(prefix)) {
    return trimmed.slice(prefix.length).trim();
  }
  return trimmed;
}

function extractDetailValue(detail: unknown): string | null {
  if (typeof detail === "string") {
    return detail.trim() ? detail : null;
  }
  if (detail && typeof detail === "object") {
    if ("message" in detail) {
      const msg = (detail as { message?: unknown }).message;
      if (typeof msg === "string" && msg.trim()) {
        return msg;
      }
    }
    return JSON.stringify(detail);
  }
  if (detail !== undefined && detail !== null) {
    return JSON.stringify(detail);
  }
  return null;
}

/**
 * Builds standard workspace-scoped headers (`X-Workspace-ID`, optional `Content-Type`,
 * optional extra headers, and optional `Authorization: Bearer <token>`).
 */
export function buildAuthHeaders(
  workspaceId: string,
  options: BuildAuthHeadersOptions = {}
): Record<string, string> {
  const { json = false, extraHeaders, getToken = getStoredAuthToken } = options;
  const headers: Record<string, string> = {
    "X-Workspace-ID": workspaceId,
  };
  if (json) {
    headers["Content-Type"] = "application/json";
  }
  if (extraHeaders) {
    Object.assign(headers, extraHeaders);
  }
  const token = getToken();
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

/**
 * Parses FastAPI / RFC 9457 error responses into a user-readable message.
 * Handles `error.invalid_params`, `error.detail`, `detail.message`, string `detail`,
 * non-string `detail`, and status fallback text.
 */
export async function parseApiError(
  response: Response,
  fallback: string,
  options: ParseApiErrorOptions = {}
): Promise<string> {
  const { includeFieldName = false, separator = "; " } = options;
  try {
    const data = (await response.json()) as ErrorPayload;
    if (data && typeof data === "object") {
      const errObj =
        data.error && typeof data.error === "object" ? data.error : undefined;
      const rawParams = Array.isArray(errObj?.invalid_params)
        ? errObj.invalid_params
        : Array.isArray(data.invalid_params)
          ? data.invalid_params
          : [];

      if (rawParams.length > 0) {
        const reasons: string[] = [];
        for (const item of rawParams as InvalidParamItem[]) {
          if (item && typeof item.reason === "string" && item.reason.trim()) {
            const cleaned = cleanValidationReason(item.reason);
            if (includeFieldName) {
              const rawName = typeof item.name === "string" ? item.name : "";
              const field = rawName.split(".").pop()?.trim();
              reasons.push(field && field !== "body" ? `${field}: ${cleaned}` : cleaned);
            } else {
              reasons.push(cleaned);
            }
          }
        }
        if (reasons.length > 0) {
          return reasons.join(separator);
        }
      }

      const errorDetail = extractDetailValue(errObj?.detail);
      if (errorDetail) {
        return errorDetail;
      }

      const topDetail = extractDetailValue(data.detail);
      if (topDetail) {
        return topDetail;
      }
    }
  } catch {
    // Ignore non-JSON error body
  }
  return `${fallback} (${response.status})`;
}
