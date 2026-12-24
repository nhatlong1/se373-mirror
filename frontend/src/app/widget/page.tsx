import React from "react";
import { headers } from "next/headers";
import { ChatWidget } from "@/components/widget/ChatWidget";
import { WidgetBlockedCard } from "@/components/widget/WidgetBlockedCard";
import { ENV } from "@/config/env";
import {
  resolveEffectiveHostDomain,
  validateWidgetSecurity,
} from "@/services/widgetSecurity";

interface WidgetPageProps {
  searchParams: Promise<{
    workspace_id?: string;
    session_id?: string;
    public_key?: string;
    host_domain?: string;
  }>;
}

/**
 * Trang được nhúng vào website doanh nghiệp qua iframe (public/embed.js).
 * Luôn xác thực public key và domain allowlist qua backend /api/chat/widget-config (de_tai_03 §1.5, BizCare §6),
 * ưu tiên Origin/Referer header thực tế thay vì chỉ tin tham số host_domain.
 */
export default async function WidgetRoutePage({ searchParams }: WidgetPageProps) {
  const { workspace_id, session_id, public_key, host_domain } = await searchParams;
  const requestHeaders = await headers();
  const resolvedWs = (workspace_id || ENV.DEFAULT_WORKSPACE_ID).trim();

  const effectiveHostDomain = resolveEffectiveHostDomain({
    origin: requestHeaders.get("origin"),
    referer: requestHeaders.get("referer"),
    hostDomain: host_domain,
  });

  const check = await validateWidgetSecurity(resolvedWs, public_key, effectiveHostDomain);
  if (!check.allowed) {
    const statusLabel = check.statusCode ? String(check.statusCode) : "network_error";
    const reason = check.detail || check.title || "Widget security validation failed";
    const hostLabel = effectiveHostDomain || "(missing)";
    const debugMessage = `[BizCare Widget] Blocked (status=${statusLabel}, host_domain=${hostLabel}, workspace_id=${resolvedWs}): ${reason}`;
    return <WidgetBlockedCard debugMessage={debugMessage} />;
  }

  return (
    <main className="w-full h-screen bg-transparent overflow-hidden relative">
      <ChatWidget
        workspaceId={resolvedWs}
        initialSessionId={check.sessionId || session_id}
        initialSessionToken={check.sessionToken}
        initialSessionExpiresAt={check.sessionExpiresAt}
        publicKey={public_key}
        hostDomain={effectiveHostDomain || host_domain}
        profileOverride={check.profile}
      />
    </main>
  );
}
