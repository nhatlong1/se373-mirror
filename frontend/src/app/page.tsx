import React from "react";
import { ChatWidget } from "@/components/widget/ChatWidget";
import { WidgetBlockedCard } from "@/components/widget/WidgetBlockedCard";

interface PageProps {
  searchParams: Promise<{
    workspace_id?: string;
    session_id?: string;
  }>;
}

/**
 * Trang thử widget cho lập trình viên: chỉ hoạt động ở chế độ phát triển cục bộ (NODE_ENV === "development").
 * Website doanh nghiệp KHÔNG dùng trang này: họ dán <script src="https://<widget-domain>/embed.js">,
 * embed.js tạo iframe tới /widget (app/widget/page.tsx, có xác thực public_key + domain allowlist + CSP).
 */
export default async function WidgetRootPage({ searchParams }: PageProps) {
  if (process.env.NODE_ENV !== "development") {
    return (
      <WidgetBlockedCard
        debugMessage="[BizCare Widget] Blocked (status=403, route=/): Root route does not support embedding in production; use embed.js with /widget."
      />
    );
  }

  const { workspace_id, session_id } = await searchParams;

  return (
    <main className="w-full h-screen bg-transparent overflow-hidden relative">
      <ChatWidget workspaceId={workspace_id} initialSessionId={session_id} />
    </main>
  );
}
