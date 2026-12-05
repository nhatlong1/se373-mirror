"use client";

import React from "react";
import { STAFF_UI_TEXT } from "@/config/constants";
import { TraceExplorerPanel } from "@/components/portal/config/TraceExplorerPanel";
import { staffTraceService } from "@/services/staffTraceService";

interface StaffTracePanelProps {
  workspaceId: string;
  initialConversation?: string | null;
}

/** I5: the same trace explorer as Portal S11, reading through the staff-guarded API. */
export function StaffTracePanel({ workspaceId, initialConversation }: StaffTracePanelProps) {
  return (
    <div className="bizcare-scroll min-h-0 flex-1 overflow-y-auto [scrollbar-gutter:stable]">
      <div className="mx-auto w-full max-w-6xl px-5 py-6 sm:px-6">
        <TraceExplorerPanel
          workspaceId={workspaceId}
          client={staffTraceService}
          title={STAFF_UI_TEXT.TRACE_PANEL_TITLE}
          description={STAFF_UI_TEXT.TRACE_PANEL_DESC}
          initialConversation={initialConversation}
        />
      </div>
    </div>
  );
}
