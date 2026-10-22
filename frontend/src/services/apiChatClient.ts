import { ChatRequestPayload, ChatResponsePayload } from "@/types";
import { ENV } from "@/config/env";

/**
 * Real Backend API Client targeting POST /api/chat/message.
 */
export async function sendApiChatMessage(
  payload: ChatRequestPayload
): Promise<ChatResponsePayload> {
  const endpoint = `${ENV.API_BASE_URL}/api/chat/message`;
  
  const response = await fetch(endpoint, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    throw new Error(`Chat API error: ${response.status} ${response.statusText}`);
  }

  return response.json();
}
