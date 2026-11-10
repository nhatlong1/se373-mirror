/**
 * Standardized API Data Contract for BizCare AI Helpdesk
 * Task P1-T3: Minimal Web Chat Widget & Mock Client Placeholder
 */

export interface ChatRequestPayload {
  workspace_id: string;
  session_id: string;
  message: string;
}

/** Cập nhật ticket do nhân viên đổi trạng thái (GET /api/chat/notifications), backend viết sẵn câu */
export interface TicketNotificationPayload {
  notification_id: string;
  ticket_id: string;
  text: string;
  created_at: string;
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
  /** Thời điểm dạng ISO 8601; component tự đổi sang kiểu "14:05" khi hiển thị */
  timestamp: string;
}

export interface ChatSessionState {
  workspaceId: string;
  sessionId: string;
  messages: ChatMessage[];
  isOpen: boolean;
  isReady: boolean;
  isLoading: boolean;
  error: string | null;
}
