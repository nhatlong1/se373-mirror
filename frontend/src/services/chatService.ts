import { ChatRequestPayload, ChatResponsePayload, ChatUpdate, TicketNotificationPayload } from "@/types";
import { ENV } from "@/config/env";
import { sendMockChatMessage } from "./mockChatClient";
import { fetchApiChatUpdates, fetchTicketNotifications, sendApiChatMessage } from "./apiChatClient";

export interface IChatService {
  sendMessage(payload: ChatRequestPayload): Promise<ChatResponsePayload>;
  /** Cập nhật ticket do nhân viên đổi trạng thái (UC-04) */
  fetchNotifications(workspaceId: string, sessionId: string): Promise<TicketNotificationPayload[]>;
  /** Câu trả lời nhân viên đã duyệt / sửa ở bước người duyệt (Phase 2) */
  fetchUpdates(workspaceId: string, sessionId: string): Promise<ChatUpdate[]>;
}

/**
 * Decoupled chat service layer.
 * Switches seamlessly between simulated mock client and real backend API
 * based on NEXT_PUBLIC_USE_MOCK environment variable.
 */
export const chatService: IChatService = {
  async sendMessage(payload: ChatRequestPayload): Promise<ChatResponsePayload> {
    if (ENV.USE_MOCK) {
      return sendMockChatMessage(payload);
    }
    return sendApiChatMessage(payload);
  },
  // Bản giả lập không có ticket thật nên không có cập nhật nào
  async fetchNotifications(workspaceId: string, sessionId: string) {
    if (ENV.USE_MOCK) return [];
    return fetchTicketNotifications(workspaceId, sessionId);
  },
  async fetchUpdates(workspaceId: string, sessionId: string): Promise<ChatUpdate[]> {
    // Mock không có bước nhân viên duyệt
    if (ENV.USE_MOCK) return [];
    return fetchApiChatUpdates(workspaceId, sessionId);
  },
};
