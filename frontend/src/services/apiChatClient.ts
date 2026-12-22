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
import { CHAT_CONSTANTS } from "@/config/constants";

export interface ChatStreamStatus {
  stage: string;
  message: string;
}

export type ChatStatusCallback = (status: ChatStreamStatus) => void;

/** Phản hồi phải có `reply` là chuỗi; sai định dạng thì coi là lỗi thay vì hiện bong bóng rỗng */
function isChatResponse(data: unknown): data is ChatResponsePayload {
  return (
    typeof data === "object" &&
    data !== null &&
    typeof (data as Record<string, unknown>).reply === "string"
  );
}

interface ParsedSseFrame {
  event: string;
  data: string;
}

/** Extract complete SSE frames delimited by blank lines, keeping any trailing partial frame. */
function extractSseFrames(buffer: string): { frames: ParsedSseFrame[]; remainder: string } {
  const normalized = buffer.replace(/\r\n/g, "\n");
  const blocks = normalized.split("\n\n");
  const remainder = blocks.pop() ?? "";
  const frames: ParsedSseFrame[] = [];

  for (const block of blocks) {
    if (!block.trim()) continue;
    let eventName = "message";
    const dataLines: string[] = [];

    for (const rawLine of block.split("\n")) {
      if (!rawLine || rawLine.startsWith(":")) continue;
      if (rawLine.startsWith("event:")) {
        eventName = rawLine.slice(6).trim() || "message";
      } else if (rawLine.startsWith("data:")) {
        const value = rawLine.slice(5);
        dataLines.push(value.startsWith(" ") ? value.slice(1) : value);
      }
    }

    if (dataLines.length > 0) {
      frames.push({ event: eventName, data: dataLines.join("\n") });
    }
  }

  return { frames, remainder };
}

async function sendLegacyChatMessage(
  payload: ChatRequestPayload,
  signal: AbortSignal
): Promise<ChatResponsePayload> {
  const endpoint = `${ENV.API_BASE_URL}/api/chat/message`;
  const response = await fetch(endpoint, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
    signal,
  });

  if (!response.ok) {
    throw new Error(`Chat API error: ${response.status} ${response.statusText}`);
  }

  const data: unknown = await response.json();
  if (!isChatResponse(data)) {
    throw new Error("Chat API error: phản hồi không có trường reply");
  }
  return data;
}

/**
 * Real Backend API Client targeting POST /api/chat/message/stream (SSE) with JSON fallback.
 * Emits intermediate status updates via `onStatus` while the orchestrator runs, then resolves
 * with the final `ChatResponsePayload` on the `done` event.
 * Quá CHAT_CONSTANTS.API_TIMEOUT_MS chưa có phản hồi thì huỷ request và báo lỗi.
 * If the caller's `signal` aborts (e.g. the customer pressed "Dừng trả lời"), the
 * promise rejects with an `AbortError` so callers can tell it apart from a timeout.
 */
export async function sendApiChatMessage(
  payload: ChatRequestPayload,
  signal?: AbortSignal,
  onStatus?: ChatStatusCallback
): Promise<ChatResponsePayload> {
  const endpoint = `${ENV.API_BASE_URL}/api/chat/message/stream`;
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), CHAT_CONSTANTS.API_TIMEOUT_MS);

  // Bridge the caller's signal into our own controller so either source can abort the request.
  const onCallerAbort = () => controller.abort();
  if (signal?.aborted) controller.abort();
  else signal?.addEventListener("abort", onCallerAbort);

  try {
    const response = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
      cache: "no-store",
    });

    if (response.status === 404 || response.status === 405) {
      return await sendLegacyChatMessage(payload, controller.signal);
    }

    if (!response.ok) {
      let detail = "";
      try {
        const errBody = (await response.json()) as { error?: { detail?: string }; detail?: string };
        detail = errBody?.error?.detail || errBody?.detail || "";
      } catch {
        // Non-JSON error body
      }
      const err = new Error(
        detail || `Chat API error: ${response.status} ${response.statusText}`
      ) as Error & { status?: number };
      err.status = response.status;
      throw err;
    }

    const contentType = response.headers.get("content-type") ?? "";
    if (!contentType.includes("text/event-stream") || !response.body) {
      const data: unknown = await response.json();
      if (!isChatResponse(data)) {
        throw new Error("Chat API error: phản hồi không có trường reply");
      }
      return data;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let finalResponse: ChatResponsePayload | null = null;

    const handleFrame = (frame: ParsedSseFrame) => {
      let parsed: unknown;
      try {
        parsed = JSON.parse(frame.data);
      } catch {
        return;
      }

      if (frame.event === "status" && typeof parsed === "object" && parsed !== null) {
        const record = parsed as Record<string, unknown>;
        if (typeof record.message === "string" && record.message.trim()) {
          onStatus?.({
            stage: typeof record.stage === "string" ? record.stage : "",
            message: record.message.trim(),
          });
        }
        return;
      }

      if (frame.event === "error") {
        const detail =
          typeof parsed === "object" &&
          parsed !== null &&
          typeof (parsed as Record<string, unknown>).detail === "string"
            ? String((parsed as Record<string, unknown>).detail)
            : "Chat API stream error";
        throw new Error(detail);
      }

      if (frame.event === "done") {
        if (!isChatResponse(parsed)) {
          throw new Error("Chat API error: phản hồi không có trường reply");
        }
        finalResponse = parsed;
      }
    };

    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const { frames, remainder } = extractSseFrames(buffer);
      buffer = remainder;
      for (const frame of frames) {
        handleFrame(frame);
      }
    }

    if (buffer.trim()) {
      const { frames } = extractSseFrames(`${buffer}\n\n`);
      for (const frame of frames) {
        handleFrame(frame);
      }
    }

    if (!finalResponse) {
      throw new Error("Chat API error: luồng phản hồi kết thúc khi chưa có kết quả");
    }
    return finalResponse;
  } catch (err) {
    if (controller.signal.aborted) {
      // The caller cancelled on purpose → not a timeout.
      if (signal?.aborted) {
        const abortErr = new Error("Aborted");
        abortErr.name = "AbortError";
        throw abortErr;
      }
      throw new Error(`Chat API timeout: quá ${CHAT_CONSTANTS.API_TIMEOUT_MS / 1000} giây chưa có phản hồi`);
    }
    throw err;
  } finally {
    clearTimeout(timeoutId);
    signal?.removeEventListener("abort", onCallerAbort);
  }
}

/**
 * Lấy các cập nhật ticket chưa hiện của phiên (mỗi cập nhật backend chỉ trả một lần).
 * Lỗi mạng thì trả mảng rỗng: lần hỏi sau sẽ lấy lại.
 */
export async function fetchTicketNotifications(
  workspaceId: string,
  sessionId: string
): Promise<TicketNotificationPayload[]> {
  const query = new URLSearchParams({ workspace_id: workspaceId, session_id: sessionId });
  try {
    const response = await fetch(`${ENV.API_BASE_URL}/api/chat/notifications?${query}`);
    if (!response.ok) return [];
    const data: unknown = await response.json();
    return Array.isArray(data)
      ? data.filter(
          (n): n is TicketNotificationPayload =>
            typeof n === "object" && n !== null && typeof (n as { text?: unknown }).text === "string"
        )
      : [];
  } catch {
    return [];
  }
}

/**
 * GET /api/chat/updates: câu trả lời nhân viên đã duyệt mà widget chưa nhận (mỗi câu chỉ trả một lần).
 */
export async function fetchApiChatUpdates(workspaceId: string, sessionId: string): Promise<ChatUpdate[]> {
  const query = new URLSearchParams({ workspace_id: workspaceId, session_id: sessionId });
  const response = await fetch(`${ENV.API_BASE_URL}/api/chat/updates?${query.toString()}`);
  if (!response.ok) {
    throw new Error(`Chat updates error: ${response.status} ${response.statusText}`);
  }
  const data = (await response.json()) as { updates?: ChatUpdate[] };
  return data.updates ?? [];
}

/**
 * POST /api/chat/tickets: Khách hàng gửi yêu cầu hỗ trợ tạo ticket từ widget (W4).
 */
export async function createSupportTicketApi(
  payload: CreateSupportTicketPayload
): Promise<CreateSupportTicketResponse> {
  const response = await fetch(`${ENV.API_BASE_URL}/api/chat/tickets`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    const errJson = await response.json().catch(() => ({}));
    const detail = errJson?.error?.detail || errJson?.detail || "Gửi yêu cầu hỗ trợ thất bại";
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }

  return await response.json();
}

/**
 * GET /api/chat/widget-config: Xác thực public key và domain allowlist trước khi nhúng (BizCare §6, de_tai_03 §1.5).
 */
export async function fetchWidgetConfig(
  workspaceId: string,
  publicKey?: string,
  domain?: string
): Promise<WidgetConfigResponse> {
  const query = new URLSearchParams({ workspace_id: workspaceId });
  if (publicKey) query.append("public_key", publicKey);
  if (domain) query.append("domain", domain);

  const response = await fetch(`${ENV.API_BASE_URL}/api/chat/widget-config?${query.toString()}`);
  if (!response.ok) {
    const errJson = await response.json().catch(() => ({}));
    const detail = errJson?.error?.detail || errJson?.detail || "Không thể tải cấu hình bảo mật widget";
    throw new Error(typeof detail === "string" ? detail : `Lỗi ${response.status}: ${response.statusText}`);
  }

  return await response.json();
}
