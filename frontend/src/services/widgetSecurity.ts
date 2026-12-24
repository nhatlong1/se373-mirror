import { ENV } from "@/config/env";
import { getWorkspaceProfile, PublicProfileOverride } from "@/config/workspaces";

export interface WidgetSecurityCheckResult {
  allowed: boolean;
  /** Server-validated allowlist domains for CSP frame-ancestors */
  allowedDomains?: string[];
  /** Public profile the owner set on the portal (S6/S7): name, greeting with AI notice, hotline, zalo */
  profile?: PublicProfileOverride;
  sessionId?: string;
  sessionToken?: string;
  sessionExpiresAt?: string;
  statusCode?: number;
  title?: string;
  detail?: string;
  icon?: string;
}

const DNS_HOSTNAME_RE =
  /^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;

const UNSAFE_CSP_CHARS_RE = /[\s;,'"`\\*<>\r\n\0]/;

/**
 * Normalize a raw domain string into a lowercase hostname (without scheme, path, or port).
 * Returns an empty string when input is empty or malformed.
 */
export function cleanHostDomain(rawDomain?: string | null): string {
  if (!rawDomain) return "";
  let value = rawDomain.trim().toLowerCase();
  if (!value) return "";

  if (value.includes("://")) {
    const [scheme, rest] = value.split("://", 2);
    if (scheme !== "http" && scheme !== "https") {
      return "";
    }
    value = rest;
  }

  const slashIdx = value.indexOf("/");
  if (slashIdx !== -1) {
    value = value.slice(0, slashIdx);
  }

  const colonIdx = value.indexOf(":");
  if (colonIdx !== -1) {
    value = value.slice(0, colonIdx);
  }

  return value.trim();
}

/**
 * Extract a normalized hostname from an HTTP Origin or Referer header.
 * Only accepts valid http:// or https:// URLs.
 */
export function extractHostFromHeader(headerValue?: string | null): string | null {
  if (!headerValue) return null;
  const trimmed = headerValue.trim();
  if (!trimmed || trimmed.toLowerCase() === "null") return null;

  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    const hostname = parsed.hostname.toLowerCase().trim();
    return hostname || null;
  } catch {
    return null;
  }
}

/**
 * Derive the effective embedding host domain.
 * Prefers server-observed Origin / Referer headers when present instead of trusting
 * the caller-supplied host_domain query parameter alone. Never defaults to localhost.
 */
export function resolveEffectiveHostDomain(options: {
  origin?: string | null;
  referer?: string | null;
  hostDomain?: string | null;
}): string {
  const originHost = extractHostFromHeader(options.origin);
  if (originHost) return originHost;

  const refererHost = extractHostFromHeader(options.referer);
  if (refererHost) return refererHost;

  return cleanHostDomain(options.hostDomain);
}

/**
 * Strictly validate and normalize a domain entry before interpolating it into a CSP header.
 * Rejects header injection attempts, wildcards, whitespace, semicolons, and invalid hostnames.
 */
export function sanitizeDomainForCsp(rawDomain: string): string | null {
  if (typeof rawDomain !== "string") return null;
  const trimmed = rawDomain.trim().toLowerCase();
  if (!trimmed || UNSAFE_CSP_CHARS_RE.test(trimmed)) {
    return null;
  }

  const cleaned = cleanHostDomain(trimmed);
  if (!cleaned || UNSAFE_CSP_CHARS_RE.test(cleaned)) {
    return null;
  }

  if (cleaned === "localhost" || cleaned === "127.0.0.1") {
    return cleaned;
  }

  if (!DNS_HOSTNAME_RE.test(cleaned)) {
    return null;
  }

  return cleaned;
}

/**
 * Build a Content-Security-Policy frame-ancestors directive from validated tenant allowlist domains.
 * Emits https://<domain> and https://*.<domain> for regular domains, and only allows
 * http(s)://localhost:* or http(s)://127.0.0.1:* when explicitly allowlisted.
 * Fails closed to `frame-ancestors 'none'` if no valid domains exist.
 */
export function buildFrameAncestorsCsp(allowedDomains?: string[] | null): string {
  if (!allowedDomains || allowedDomains.length === 0) {
    return "frame-ancestors 'none'";
  }

  const origins = new Set<string>();
  for (const raw of allowedDomains) {
    const safeDomain = sanitizeDomainForCsp(raw);
    if (!safeDomain) continue;

    if (safeDomain === "localhost") {
      origins.add("http://localhost:*");
      origins.add("https://localhost:*");
    } else if (safeDomain === "127.0.0.1") {
      origins.add("http://127.0.0.1:*");
      origins.add("https://127.0.0.1:*");
    } else {
      origins.add(`https://${safeDomain}`);
      origins.add(`https://*.${safeDomain}`);
    }
  }

  if (origins.size === 0) {
    return "frame-ancestors 'none'";
  }

  return `frame-ancestors 'self' ${Array.from(origins).join(" ")}`;
}

/**
 * Validate workspace public key and host domain against mock config or backend /api/chat/widget-config.
 * Fails closed when hostDomain is empty.
 */
export async function validateWidgetSecurity(
  workspaceId: string,
  publicKey?: string,
  hostDomain?: string
): Promise<WidgetSecurityCheckResult> {
  const cleanHost = cleanHostDomain(hostDomain);
  if (!cleanHost) {
    return {
      allowed: false,
      statusCode: 403,
      icon: "🚫",
      title: "Nhúng Widget bị Từ chối (403)",
      detail: "Thiếu tên miền nhúng (domain) hợp lệ cho workspace này.",
    };
  }

  if (ENV.USE_MOCK) {
    const profile = getWorkspaceProfile(workspaceId);
    const allowedDomains = profile.allowedDomains ?? [];
    const isDomainAllowed = allowedDomains.some((d) => {
      const cleanAllowed = cleanHostDomain(d);
      return Boolean(cleanAllowed && (cleanHost === cleanAllowed || cleanHost.endsWith("." + cleanAllowed)));
    });
    if (!isDomainAllowed) {
      return {
        allowed: false,
        statusCode: 403,
        icon: "🚫",
        title: "Nhúng Widget bị Từ chối",
        detail: `Tên miền '${cleanHost}' chưa được phép nhúng widget cho doanh nghiệp đã chọn.`,
      };
    }
    if (!publicKey || !profile.publicKey || publicKey.trim() !== profile.publicKey) {
      return {
        allowed: false,
        statusCode: 401,
        icon: "⚠️",
        title: "Public Key Không Hợp Lệ",
        detail: "Mã nhúng không đúng hoặc chưa được cấu hình cho doanh nghiệp này.",
      };
    }
    return { allowed: true, allowedDomains };
  }

  const query = new URLSearchParams({ workspace_id: workspaceId, domain: cleanHost });
  if (publicKey) query.append("public_key", publicKey);

  try {
    const response = await fetch(
      `${ENV.API_BASE_URL}/api/chat/widget-config?${query.toString()}`,
      { cache: "no-store" }
    );
    if (response.ok) {
      const data = await response.json().catch(() => ({}));
      const allowedDomains = Array.isArray(data?.allowed_domains)
        ? data.allowed_domains.filter((item: unknown): item is string => typeof item === "string")
        : [];
      return {
        allowed: true,
        allowedDomains,
        profile: (data?.profile ?? {}) as PublicProfileOverride,
        sessionId: typeof data?.session_id === "string" ? data.session_id : undefined,
        sessionToken: typeof data?.session_token === "string" ? data.session_token : undefined,
        sessionExpiresAt:
          typeof data?.session_expires_at === "string" ? data.session_expires_at : undefined,
      };
    }
    const errJson = await response.json().catch(() => ({}));
    const detail =
      errJson?.error?.detail ||
      errJson?.detail ||
      "Public key hoặc tên miền không được cấp quyền nhúng widget cho workspace này.";
    return {
      allowed: false,
      statusCode: response.status,
      icon: response.status === 401 ? "⚠️" : "🚫",
      title:
        response.status === 401
          ? "Public Key Không Hợp Lệ (401)"
          : "Nhúng Widget bị Từ chối (403)",
      detail: typeof detail === "string" ? detail : JSON.stringify(detail),
    };
  } catch {
    return {
      allowed: false,
      icon: "🔌",
      title: "Không thể xác thực Widget",
      detail: `Không kết nối được tới máy chủ xác thực cấu hình widget cho workspace '${workspaceId}'.`,
    };
  }
}
