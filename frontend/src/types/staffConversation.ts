/** Read-only conversation context returned by GET /api/v1/staff/conversations/{session_id}. */

export type ConversationTurnRole = "customer" | "assistant";

export interface ConversationTurn {
  role: ConversationTurnRole;
  content: string;
  timestamp?: string | null;
}

export interface StaffConversationContextResponse {
  session_id: string;
  workspace_id: string;
  turns: ConversationTurn[];
  total_turns: number;
  has_more: boolean;
}
