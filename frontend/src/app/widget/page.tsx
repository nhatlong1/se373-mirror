import React from "react";
import { ChatWidget } from "@/components/widget/ChatWidget";
import { getWorkspaceProfile } from "@/config/workspaces";
import { ENV } from "@/config/env";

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
 * Kiểm tra tên miền máy chủ nhúng và public key theo de_tai_03 §1.5 và BizCare §6.
 */
export default async function WidgetRoutePage({ searchParams }: WidgetPageProps) {
  const { workspace_id, session_id, public_key, host_domain } = await searchParams;
  const resolvedWs = workspace_id || ENV.DEFAULT_WORKSPACE_ID;
  const profile = getWorkspaceProfile(resolvedWs);

  // Kiểm tra tên miền theo danh sách allowlist (BizCare §6, de_tai_03 §1.5)
  if (host_domain) {
    const cleanHost = host_domain.toLowerCase().split(":")[0].trim();
    const isDomainAllowed =
      cleanHost === "localhost" ||
      cleanHost === "127.0.0.1" ||
      (profile.allowedDomains &&
        profile.allowedDomains.some(
          (d) => cleanHost === d || cleanHost.endsWith("." + d)
        ));

    if (!isDomainAllowed) {
      return (
        <main className="w-full h-screen bg-transparent flex items-center justify-center p-4">
          <div className="bg-red-50 dark:bg-zinc-900 border border-red-300 dark:border-red-900 text-red-700 dark:text-red-400 p-4 rounded-xl shadow-lg max-w-sm text-center text-xs">
            <div className="text-2xl mb-1">🚫</div>
            <div className="font-bold text-sm mb-1">Nhúng Widget bị Từ chối</div>
            <p className="leading-relaxed">
              Tên miền <strong>&apos;{cleanHost}&apos;</strong> không nằm trong danh sách được phép nhúng (domain allowlist) của workspace <strong>&apos;{resolvedWs}&apos;</strong> theo quy định an toàn BizCare §6 &amp; de_tai_03 §1.5.
            </p>
          </div>
        </main>
      );
    }
  }

  // Kiểm tra public key nếu có cung cấp
  if (public_key && profile.publicKey && public_key.trim() !== profile.publicKey) {
    return (
      <main className="w-full h-screen bg-transparent flex items-center justify-center p-4">
        <div className="bg-amber-50 dark:bg-zinc-900 border border-amber-300 dark:border-amber-900 text-amber-700 dark:text-amber-400 p-4 rounded-xl shadow-lg max-w-sm text-center text-xs">
          <div className="text-2xl mb-1">⚠️</div>
          <div className="font-bold text-sm mb-1">Public Key Không Hợp Lệ</div>
          <p className="leading-relaxed">
            Mã khóa công khai (public key) không khớp với cấu hình workspace <strong>&apos;{resolvedWs}&apos;</strong>.
          </p>
        </div>
      </main>
    );
  }

  return (
    <main className="w-full h-screen bg-transparent overflow-hidden relative">
      <ChatWidget workspaceId={workspace_id} initialSessionId={session_id} />
    </main>
  );
}
