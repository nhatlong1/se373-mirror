/**
 * Standardized API Data Contract for BizCare AI Helpdesk
 * Task P1-T3: Minimal Web Chat Widget & Mock Client Placeholder
 */

export interface ChatRequestPayload {
  workspace_id: string;
  session_id: string;
  message: string;
}

export interface ChatResponsePayload {
  reply: string;
  timestamp: string;
  run_id?: string;
}

export type MessageSender = "user" | "agent" | "system";

export interface ChatMessage {
  id: string;
  sender: MessageSender;
  text: string;
  timestamp: string;
}

export interface ChatSessionState {
  workspaceId: string;
  sessionId: string;
  messages: ChatMessage[];
  isLoading: boolean;
  isEscalated: boolean;
  error: string | null;
}
