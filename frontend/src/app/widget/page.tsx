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
        detail: `Tên miền '${cleanHost}' không nằm trong danh sách được phép nhúng (domain allowlist) của workspace '${workspaceId}' theo quy định an toàn BizCare §6 & de_tai_03 §1.5.`,
      };
    }
    if (!publicKey || !profile.publicKey || publicKey.trim() !== profile.publicKey) {
      return {
        allowed: false,
        icon: "⚠️",
        title: "Public Key Không Hợp Lệ",
        detail: `Mã khóa công khai (public key) thiếu hoặc không khớp với cấu hình workspace '${workspaceId}'.`,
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
      return { allowed: true, profile: (data?.profile ?? {}) as PublicProfileOverride };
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
      <ChatWidget workspaceId={resolvedWs} initialSessionId={session_id} profileOverride={check.profile} />
    </main>
  );
}
