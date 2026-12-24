import React from "react";
import { ChatWidget } from "@/components/widget/ChatWidget";
import { WidgetBlockedCard } from "@/components/widget/WidgetBlockedCard";
import { getWorkspaceProfile, PublicProfileOverride } from "@/config/workspaces";
import { ENV } from "@/config/env";

interface WidgetPageProps {
  searchParams: Promise<{
    workspace_id?: string;
    session_id?: string;
    public_key?: string;
    host_domain?: string;
  }>;
}

interface SecurityCheckResult {
  allowed: boolean;
  /** Public profile the owner set on the portal (S6/S7): name, greeting with AI notice, hotline, zalo */
  profile?: PublicProfileOverride;
  sessionId?: string;
  sessionToken?: string;
  sessionExpiresAt?: string;
  title?: string;
  detail?: string;
  icon?: string;
}

async function validateWidgetSecurity(
  workspaceId: string,
  publicKey?: string,
  hostDomain?: string
): Promise<SecurityCheckResult> {
  if (ENV.USE_MOCK) {
    const profile = getWorkspaceProfile(workspaceId);
    const cleanHost = (hostDomain || "localhost").toLowerCase().split(":")[0].trim();
    const isDomainAllowed = Boolean(
      profile.allowedDomains &&
        profile.allowedDomains.some((d) => cleanHost === d || cleanHost.endsWith("." + d))
    );
    if (!isDomainAllowed) {
      return {
        allowed: false,
        icon: "🚫",
        title: "Nhúng Widget bị Từ chối",
        detail: `Tên miền '${cleanHost}' chưa được phép nhúng widget cho doanh nghiệp đã chọn.`,
      };
    }
    if (!publicKey || !profile.publicKey || publicKey.trim() !== profile.publicKey) {
      return {
        allowed: false,
        icon: "⚠️",
        title: "Public Key Không Hợp Lệ",
        detail: "Mã nhúng không đúng hoặc chưa được cấu hình cho doanh nghiệp này.",
      };
    }
    return { allowed: true };
  }

  const query = new URLSearchParams({ workspace_id: workspaceId });
  if (publicKey) query.append("public_key", publicKey);
  if (hostDomain) query.append("domain", hostDomain);

  try {
    const response = await fetch(
      `${ENV.API_BASE_URL}/api/chat/widget-config?${query.toString()}`,
      { cache: "no-store" }
    );
    if (response.ok) {
      const data = await response.json().catch(() => ({}));
      return {
        allowed: true,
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

/**
 * Trang được nhúng vào website doanh nghiệp qua iframe (public/embed.js).
 * Luôn xác thực public key và domain allowlist qua backend /api/chat/widget-config (de_tai_03 §1.5, BizCare §6).
 */
export default async function WidgetRoutePage({ searchParams }: WidgetPageProps) {
  const { workspace_id, session_id, public_key, host_domain } = await searchParams;
  const resolvedWs = (workspace_id || ENV.DEFAULT_WORKSPACE_ID).trim();

  const check = await validateWidgetSecurity(resolvedWs, public_key, host_domain);
  if (!check.allowed) {
    return (
      <WidgetBlockedCard
        title={check.title || "Nhúng Widget bị Từ chối"}
        detail={check.detail || "Không đủ quyền nhúng widget."}
        icon={check.icon || "🚫"}
      />
    );
  }

  return (
    <main className="w-full h-screen bg-transparent overflow-hidden relative">
      <ChatWidget
        workspaceId={resolvedWs}
        initialSessionId={check.sessionId || session_id}
        initialSessionToken={check.sessionToken}
        initialSessionExpiresAt={check.sessionExpiresAt}
        publicKey={public_key}
        hostDomain={host_domain}
        profileOverride={check.profile}
      />
    </main>
  );
}
