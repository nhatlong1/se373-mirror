import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { ENV } from "@/config/env";
import {
  buildFrameAncestorsCsp,
  resolveEffectiveHostDomain,
  validateWidgetSecurity,
} from "@/services/widgetSecurity";

/**
 * Next.js 16 Proxy enforcing dynamic Content-Security-Policy: frame-ancestors headers on /widget.
 * Derives the embedding host from request Origin/Referer headers when present and validates against
 * /api/chat/widget-config, failing closed to frame-ancestors 'none' on any authorization failure.
 */
export async function proxy(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const workspaceId = (searchParams.get("workspace_id") || ENV.DEFAULT_WORKSPACE_ID).trim();
  const publicKey = searchParams.get("public_key") || undefined;
  const hostDomain = searchParams.get("host_domain") || undefined;

  const effectiveHostDomain = resolveEffectiveHostDomain({
    origin: request.headers.get("origin"),
    referer: request.headers.get("referer"),
    hostDomain,
  });

  const check = await validateWidgetSecurity(workspaceId, publicKey, effectiveHostDomain);
  const response = NextResponse.next();

  if (check.allowed) {
    const csp = buildFrameAncestorsCsp(check.allowedDomains);
    response.headers.set("Content-Security-Policy", csp);
    response.headers.delete("X-Frame-Options");
  } else {
    response.headers.set("Content-Security-Policy", "frame-ancestors 'none'");
    response.headers.set("X-Frame-Options", "DENY");
  }

  return response;
}

export const config = {
  matcher: ["/widget", "/widget/:path*"],
};
