import React from "react";
import { ChatWidget } from "@/components/widget/ChatWidget";

interface PageProps {
  searchParams: Promise<{
    workspace_id?: string;
    session_id?: string;
  }>;
}

/**
 * Trang thử widget cho lập trình viên: khung chat trên nền trống.
 * Website doanh nghiệp KHÔNG dùng trang này: họ dán <script src="https://<widget-domain>/embed.js">,
 * embed.js tạo iframe tới /widget (app/widget/page.tsx, chỉ có khung chat). Demo: node demo/serve.mjs.
 */
export default async function WidgetRootPage({ searchParams }: PageProps) {
  const { workspace_id, session_id } = await searchParams;

  return (
    <main className="w-full h-screen bg-transparent overflow-hidden relative">
      <ChatWidget workspaceId={workspace_id} initialSessionId={session_id} />
    </main>
  );
}
