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
 * Designed specifically for tenants to embed via <iframe>:
 * <iframe src="https://<widget-domain>?workspace_id=<TENANT_ID>" />
 */
export default async function WidgetRootPage({ searchParams }: PageProps) {
  const { workspace_id, session_id } = await searchParams;

  return (
    <main className="w-full h-screen flex flex-col justify-end p-2 sm:p-4 bg-transparent overflow-hidden">
      <ChatWidget
        workspaceId={workspace_id}
        initialSessionId={session_id}
        isEmbeddedInIframe={true}
      />
    </main>
  );
}
