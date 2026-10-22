import { ChatRequestPayload, ChatResponsePayload } from "@/types";
import { ENV } from "@/config/env";
import { CHAT_CONSTANTS } from "@/config/constants";

/** Phản hồi phải có `reply` là chuỗi; sai định dạng thì coi là lỗi thay vì hiện bong bóng rỗng */
function isChatResponse(data: unknown): data is ChatResponsePayload {
  return (
    typeof data === "object" &&
    data !== null &&
    typeof (data as Record<string, unknown>).reply === "string"
  );
}

/**
 * Real Backend API Client targeting POST /api/chat/message.
 * Quá CHAT_CONSTANTS.API_TIMEOUT_MS chưa có phản hồi thì huỷ request và báo lỗi.
 */
export async function sendApiChatMessage(
  payload: ChatRequestPayload
): Promise<ChatResponsePayload> {
  const endpoint = `${ENV.API_BASE_URL}/api/chat/message`;
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), CHAT_CONSTANTS.API_TIMEOUT_MS);

  try {
    const response = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });

    if (!response.ok) {
      throw new Error(`Chat API error: ${response.status} ${response.statusText}`);
    }

    const data: unknown = await response.json();
    if (!isChatResponse(data)) {
      throw new Error("Chat API error: phản hồi không có trường reply");
    }
    return data;
  } catch (err) {
    if (controller.signal.aborted) {
      throw new Error(`Chat API timeout: quá ${CHAT_CONSTANTS.API_TIMEOUT_MS / 1000} giây chưa có phản hồi`);
    }
    throw err;
  } finally {
    clearTimeout(timeoutId);
  }
}
