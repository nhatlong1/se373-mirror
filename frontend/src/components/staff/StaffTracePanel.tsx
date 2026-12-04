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
    <div className="h-full overflow-y-auto p-4">
      <TraceExplorerPanel
        workspaceId={workspaceId}
        client={staffTraceService}
        code="I5"
        title={STAFF_UI_TEXT.TRACE_PANEL_TITLE}
        description={STAFF_UI_TEXT.TRACE_PANEL_DESC}
        initialConversation={initialConversation}
      />
    </div>
  );
}
