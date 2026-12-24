/**
 * Read-only conversation context service for Staff Inbox (Reviews & Tickets).
 * Fetches up to the latest 20 customer/AI turns from GET /api/v1/staff/conversations/{session_id}.
 */

import { ENV } from "@/config/env";
import { buildAuthHeaders, parseApiError } from "./apiClient";
import { StaffConversationContextResponse } from "@/types/staffConversation";

const MAX_CONTEXT_TURNS = 20;

export const staffConversationService = {
  async getContext(
    workspaceId: string,
    sessionId: string,
    limit: number = MAX_CONTEXT_TURNS
  ): Promise<StaffConversationContextResponse> {
    const cleanSession = sessionId.trim();
    if (!cleanSession) {
      return {
        session_id: "",
        workspace_id: workspaceId,
        turns: [],
        total_turns: 0,
        has_more: false,
      };
    }

    const cappedLimit = Math.min(Math.max(1, limit), MAX_CONTEXT_TURNS);
    const url = `${ENV.API_BASE_URL}/api/v1/staff/conversations/${encodeURIComponent(
      cleanSession
    )}?limit=${cappedLimit}`;

    const res = await fetch(url, {
      method: "GET",
      headers: buildAuthHeaders(workspaceId),
    });

    if (!res.ok) {
      throw new Error(await parseApiError(res, "Không thể tải ngữ cảnh hội thoại"));
    }

    return (await res.json()) as StaffConversationContextResponse;
  },
};
