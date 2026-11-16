import React from "react";
import Link from "next/link";
import { ChatWidget } from "@/components/widget/ChatWidget";

interface PageProps {
  searchParams: Promise<{
    workspace_id?: string;
    session_id?: string;
  }>;
}

/**
 * Trang thử widget cho lập trình viên: khung chat trên nền trống + lối tắt sang trang nhân viên & portal doanh nghiệp.
 * Website doanh nghiệp KHÔNG dùng trang này: họ dán <script src="https://<widget-domain>/embed.js">,
 * embed.js tạo iframe tới /widget (app/widget/page.tsx, chỉ có khung chat). Demo: node demo/serve.mjs.
 */
export default async function WidgetRootPage({ searchParams }: PageProps) {
  const { workspace_id, session_id } = await searchParams;

  return (
    <main className="w-full h-screen bg-transparent overflow-hidden relative">
      <div className="absolute bottom-4 left-4 z-50 flex flex-wrap gap-2">
        <Link
          href="/portal"
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-semibold bg-blue-600 text-white shadow-sm hover:bg-blue-700 transition-all backdrop-blur-sm"
        >
          <span>🏢 Portal Doanh nghiệp (Kho Tri thức)</span>
        </Link>
        <Link
          href="/staff/reviews"
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-semibold bg-white/90 dark:bg-zinc-800/90 text-zinc-700 dark:text-zinc-200 border border-zinc-200 dark:border-zinc-700 shadow-sm hover:bg-zinc-100 transition-all backdrop-blur-sm"
        >
          <span>✅ Duyệt câu trả lời</span>
        </Link>
        <Link
          href="/staff/inbox"
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-semibold bg-white/90 dark:bg-zinc-800/90 text-zinc-700 dark:text-zinc-200 border border-zinc-200 dark:border-zinc-700 shadow-sm hover:bg-zinc-100 dark:hover:bg-zinc-750 transition-all backdrop-blur-sm"
        >
          <span>📥 Hộp thư nhân viên (Staff Inbox)</span>
          <span className="text-blue-600 dark:text-blue-400 font-bold">→</span>
        </Link>
      </div>
      <ChatWidget workspaceId={workspace_id} initialSessionId={session_id} />
    </main>
  );
}
