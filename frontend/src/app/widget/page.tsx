import React from "react";
import { ChatWidget } from "@/components/widget/ChatWidget";

interface WidgetPageProps {
  searchParams: Promise<{
    workspace_id?: string;
    session_id?: string;
  }>;
}

/**
 * Trang được nhúng vào website doanh nghiệp qua iframe (public/embed.js).
 * Chỉ có khung chat: không có nút dẫn sang trang nhân viên như trang gốc "/", vì iframe lúc
 * thu nhỏ chỉ to bằng nút chat và mọi thứ khác sẽ đè lên nút.
 */
export default async function WidgetRoutePage({ searchParams }: WidgetPageProps) {
  const { workspace_id, session_id } = await searchParams;
  return (
    <main className="w-full h-screen bg-transparent overflow-hidden relative">
      <ChatWidget workspaceId={workspace_id} initialSessionId={session_id} />
    </main>
  );
}
