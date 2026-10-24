import { ChatRequestPayload, ChatResponsePayload } from "@/types";
import { ENV } from "@/config/env";
import { sendMockChatMessage } from "./mockChatClient";
import { sendApiChatMessage } from "./apiChatClient";

export interface IChatService {
  sendMessage(payload: ChatRequestPayload): Promise<ChatResponsePayload>;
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
};
