import React from "react";
import { ChatWidget } from "@/components/widget/ChatWidget";

interface PageProps {
  searchParams: Promise<{
    workspace_id?: string;
    session_id?: string;
  }>;
}

/**
 * Root entry point for BizCare Core Chat Widget (Next.js 16+ App Router).
 * Website doanh nghiệp không tự viết iframe mà dán thẻ <script src="https://<widget-domain>/embed.js">;
 * embed.js tạo <iframe src="https://<widget-domain>/widget?workspace_id=<TENANT_ID>">.
 */
export default async function WidgetRootPage({ searchParams }: PageProps) {
  const { workspace_id, session_id } = await searchParams;

  return (
    <main className="w-full h-screen bg-transparent overflow-hidden">
      <ChatWidget workspaceId={workspace_id} initialSessionId={session_id} />
    </main>
  );
}
