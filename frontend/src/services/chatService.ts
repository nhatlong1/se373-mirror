import {
  ChatRequestPayload,
  ChatResponsePayload,
  ChatUpdate,
  TicketNotificationPayload,
  CreateSupportTicketPayload,
  CreateSupportTicketResponse,
  WidgetConfigResponse,
} from "@/types";
import { ENV } from "@/config/env";
import { sendMockChatMessage } from "./mockChatClient";
import {
  ChatStatusCallback,
  createSupportTicketApi,
  fetchApiChatUpdates,
  fetchTicketNotifications,
  fetchWidgetConfig,
  sendApiChatMessage,
} from "./apiChatClient";

export interface IChatService {
  sendMessage(
    payload: ChatRequestPayload,
    signal?: AbortSignal,
    onStatus?: ChatStatusCallback
  ): Promise<ChatResponsePayload>;
  /** Cập nhật ticket do nhân viên đổi trạng thái (UC-04) */
  fetchNotifications(workspaceId: string, sessionId: string): Promise<TicketNotificationPayload[]>;
  /** Câu trả lời nhân viên đã duyệt / sửa ở bước người duyệt (Phase 2) */
  fetchUpdates(workspaceId: string, sessionId: string): Promise<ChatUpdate[]>;
  /** Khách hàng tạo ticket yêu cầu hỗ trợ qua nút W4 (BizCare §1.4.3) */
  createSupportTicket(payload: CreateSupportTicketPayload): Promise<CreateSupportTicketResponse>;
  /** Kiểm tra public key và domain allowlist (BizCare §6, de_tai_03 §1.5) */
  fetchWidgetConfig(workspaceId: string, publicKey?: string, domain?: string): Promise<WidgetConfigResponse>;
}

/**
 * Decoupled chat service layer.
 * Switches seamlessly between simulated mock client and real backend API
 * based on NEXT_PUBLIC_USE_MOCK environment variable.
 */
export const chatService: IChatService = {
  async sendMessage(
    payload: ChatRequestPayload,
    signal?: AbortSignal,
    onStatus?: ChatStatusCallback
  ): Promise<ChatResponsePayload> {
    if (ENV.USE_MOCK) {
      return sendMockChatMessage(payload, signal);
    }
    return sendApiChatMessage(payload, signal, onStatus);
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
  async createSupportTicket(payload: CreateSupportTicketPayload): Promise<CreateSupportTicketResponse> {
    if (ENV.USE_MOCK) {
      return {
        ticket_id: "MOCK-TICK-8888",
        message: "Yêu cầu hỗ trợ đã được gửi (chế độ giả lập mock). Nhân viên sẽ liên hệ lại sớm nhất.",
        status: "open",
        created_at: new Date().toISOString(),
      };
    }
    return createSupportTicketApi(payload);
  },
  async fetchWidgetConfig(workspaceId: string, publicKey?: string, domain?: string): Promise<WidgetConfigResponse> {
    if (ENV.USE_MOCK) {
      return {
        workspace_id: workspaceId,
        public_key: publicKey || "mock_key",
        allowed: true,
        allowed_domains: ["localhost", "127.0.0.1"],
      };
    }
    return fetchWidgetConfig(workspaceId, publicKey, domain);
  },
};
