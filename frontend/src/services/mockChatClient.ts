import { ChatRequestPayload, ChatResponsePayload } from "@/types";

/**
 * Simulated Mock Client.
 * Introduces 500ms–1000ms latency to realistically mimic backend streaming / AI response time.
 */
export async function sendMockChatMessage(
  payload: ChatRequestPayload
): Promise<ChatResponsePayload> {
  // Simulated latency of 500ms–1000ms
  const latency = Math.floor(Math.random() * 500) + 500;
  await new Promise((resolve) => setTimeout(resolve, latency));

  return {
    reply: `[BizCare Mock AI] Received your message for workspace "${payload.workspace_id}": "${payload.message}". How can I help you further?`,
    timestamp: new Date().toISOString(),
    run_id: `mock-run-${Date.now()}`,
  };
}
