import { ChatRequestPayload, ChatResponsePayload, TicketNotificationPayload } from "@/types";
import { ENV } from "@/config/env";
import { sendMockChatMessage } from "./mockChatClient";
import { fetchTicketNotifications, sendApiChatMessage } from "./apiChatClient";

export interface IChatService {
  sendMessage(payload: ChatRequestPayload): Promise<ChatResponsePayload>;
  fetchNotifications(workspaceId: string, sessionId: string): Promise<TicketNotificationPayload[]>;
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
};
