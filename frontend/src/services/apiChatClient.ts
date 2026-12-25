import {
  ChatCitation,
  ChatEventsSubscribeOptions,
  ChatRequestPayload,
  ChatResponsePayload,
  ChatSessionEvent,
  ChatUpdate,
  TicketNotificationPayload,
  CreateSupportTicketPayload,
  CreateSupportTicketResponse,
  WidgetConfigResponse,
} from "@/types";
import { ENV } from "@/config/env";
import { CHAT_CONSTANTS } from "@/config/constants";
import { getWorkspaceProfile } from "@/config/workspaces";
import { SseHttpError } from "@/utils/managedSse";

export const WIDGET_SESSION_HEADER = "X-Widget-Session-Token";
const WIDGET_SESSION_STORAGE_PREFIX = "bizcare:widget-session:";

export interface WidgetSessionAuth {
  workspaceId: string;
  sessionId: string;
  token: string;
  expiresAt?: string;
}

export interface WidgetBootstrapOptions {
  publicKey?: string;
  domain?: string;
}

type WidgetSessionListener = (auth: WidgetSessionAuth) => void;

const widgetSessions = new Map<string, WidgetSessionAuth>();
const widgetBootstrapConfigs = new Map<string, WidgetBootstrapOptions>();
const inFlightBootstraps = new Map<string, Promise<WidgetSessionAuth | null>>();
const widgetSessionListeners = new Set<WidgetSessionListener>();

function isBrowser(): boolean {
  return typeof window !== "undefined";
}

function readPersistedWidgetSession(workspaceId: string): WidgetSessionAuth | null {
  if (!isBrowser()) return null;
  try {
    const raw = window.localStorage.getItem(WIDGET_SESSION_STORAGE_PREFIX + workspaceId);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (
      typeof parsed === "object" &&
      parsed !== null &&
      typeof (parsed as Record<string, unknown>).workspaceId === "string" &&
      typeof (parsed as Record<string, unknown>).sessionId === "string" &&
      typeof (parsed as Record<string, unknown>).token === "string"
    ) {
      const record = parsed as Record<string, unknown>;
      return {
        workspaceId: record.workspaceId as string,
        sessionId: record.sessionId as string,
        token: record.token as string,
        expiresAt: typeof record.expiresAt === "string" ? record.expiresAt : undefined,
      };
    }
  } catch {
    // Ignore storage errors (private mode / blocked third-party storage)
  }
  return null;
}

function persistWidgetSession(auth: WidgetSessionAuth): void {
  if (!isBrowser()) return;
  try {
    window.localStorage.setItem(
      WIDGET_SESSION_STORAGE_PREFIX + auth.workspaceId,
      JSON.stringify(auth)
    );
  } catch {
    // Ignore storage quota/permission errors
  }
}

function removePersistedWidgetSession(workspaceId: string): void {
  if (!isBrowser()) return;
  try {
    window.localStorage.removeItem(WIDGET_SESSION_STORAGE_PREFIX + workspaceId);
  } catch {
    // Ignore storage errors
  }
}

export function onWidgetSessionChange(listener: WidgetSessionListener): () => void {
  widgetSessionListeners.add(listener);
  return () => {
    widgetSessionListeners.delete(listener);
  };
}

export function setWidgetSession(auth: WidgetSessionAuth): void {
  widgetSessions.set(auth.workspaceId, auth);
  persistWidgetSession(auth);
  for (const listener of widgetSessionListeners) {
    try {
      listener(auth);
    } catch {
      // Never break caller on listener error
    }
  }
}

export function getWidgetSession(workspaceId: string): WidgetSessionAuth | null {
  const cached = widgetSessions.get(workspaceId);
  if (cached) return cached;
  const persisted = readPersistedWidgetSession(workspaceId);
  if (persisted) {
    widgetSessions.set(workspaceId, persisted);
    return persisted;
  }
  return null;
}

export function clearWidgetSession(workspaceId: string): void {
  widgetSessions.delete(workspaceId);
  removePersistedWidgetSession(workspaceId);
}

export function registerWidgetBootstrap(
  workspaceId: string,
  options: WidgetBootstrapOptions
): void {
  const existing = widgetBootstrapConfigs.get(workspaceId) ?? {};
  widgetBootstrapConfigs.set(workspaceId, {
    publicKey: options.publicKey ?? existing.publicKey,
    domain: options.domain ?? existing.domain,
  });
}

function resolveBootstrapOptions(
  workspaceId: string,
  overrides?: WidgetBootstrapOptions
): WidgetBootstrapOptions {
  const registered = widgetBootstrapConfigs.get(workspaceId);
  const profile = getWorkspaceProfile(workspaceId);
  const browserHost = isBrowser() ? window.location.hostname || undefined : undefined;
  return {
    publicKey: overrides?.publicKey ?? registered?.publicKey ?? profile.publicKey,
    domain: overrides?.domain ?? registered?.domain ?? browserHost,
  };
}

export async function bootstrapWidgetSession(
  workspaceId: string,
  options?: WidgetBootstrapOptions & { previousToken?: string }
): Promise<WidgetSessionAuth | null> {
  const inflight = inFlightBootstraps.get(workspaceId);
  if (inflight) return inflight;

  const task = (async (): Promise<WidgetSessionAuth | null> => {
    try {
      const resolved = resolveBootstrapOptions(workspaceId, options);
      const previousToken = options?.previousToken ?? getWidgetSession(workspaceId)?.token;
      const cfg = await fetchWidgetConfig(
        workspaceId,
        resolved.publicKey,
        resolved.domain,
        previousToken
      );
      if (cfg.session_token && cfg.session_id) {
        return getWidgetSession(workspaceId);
      }
      return null;
    } catch {
      return null;
    } finally {
      inFlightBootstraps.delete(workspaceId);
    }
  })();

  inFlightBootstraps.set(workspaceId, task);
  return task;
}

function buildWidgetAuthHeaders(
  workspaceId: string,
  baseHeaders: Record<string, string> = {},
  tokenOverride?: string
): Record<string, string> {
  const token = tokenOverride ?? getWidgetSession(workspaceId)?.token;
  if (!token) return { ...baseHeaders };
  return {
    ...baseHeaders,
    [WIDGET_SESSION_HEADER]: token,
  };
}

export interface ChatStreamStatus {
  stage: string;
  message: string;
}

export type ChatStatusCallback = (status: ChatStreamStatus) => void;

export interface ChatStreamPart {
  index: number;
  handler: string;
  text: string;
  citations?: ChatCitation[];
}

export type ChatPartialCallback = (part: ChatStreamPart) => void;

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
  signal: AbortSignal,
  hasRetried = false
): Promise<ChatResponsePayload> {
  const endpoint = `${ENV.API_BASE_URL}/api/chat/message`;
  const currentAuth = getWidgetSession(payload.workspace_id);
  const requestPayload: ChatRequestPayload = currentAuth
    ? { ...payload, session_id: currentAuth.sessionId }
    : payload;

  const response = await fetch(endpoint, {
    method: "POST",
    headers: buildWidgetAuthHeaders(
      payload.workspace_id,
      { "Content-Type": "application/json" },
      currentAuth?.token
    ),
    body: JSON.stringify(requestPayload),
    signal,
  });

  if (response.status === 401 && !hasRetried) {
    const refreshed = await bootstrapWidgetSession(payload.workspace_id, {
      previousToken: currentAuth?.token,
    });
    if (refreshed) {
      return sendLegacyChatMessage(
        { ...payload, session_id: refreshed.sessionId },
        signal,
        true
      );
    }
  }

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
  onStatus?: ChatStatusCallback,
  onPartial?: ChatPartialCallback
): Promise<ChatResponsePayload> {
  const endpoint = `${ENV.API_BASE_URL}/api/chat/message/stream`;
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), CHAT_CONSTANTS.API_TIMEOUT_MS);

  // Bridge the caller's signal into our own controller so either source can abort the request.
  const onCallerAbort = () => controller.abort();
  if (signal?.aborted) controller.abort();
  else signal?.addEventListener("abort", onCallerAbort);

  const performStreamFetch = async (
    reqPayload: ChatRequestPayload,
    tokenOverride?: string
  ): Promise<Response> =>
    fetch(endpoint, {
      method: "POST",
      headers: buildWidgetAuthHeaders(
        reqPayload.workspace_id,
        {
          "Content-Type": "application/json",
          Accept: "text/event-stream",
        },
        tokenOverride
      ),
      body: JSON.stringify(reqPayload),
      signal: controller.signal,
      cache: "no-store",
    });

  try {
    const currentAuth = getWidgetSession(payload.workspace_id);
    let activePayload: ChatRequestPayload = currentAuth
      ? { ...payload, session_id: currentAuth.sessionId }
      : payload;
    let response = await performStreamFetch(activePayload, currentAuth?.token);

    if (response.status === 401) {
      const refreshed = await bootstrapWidgetSession(payload.workspace_id, {
        previousToken: currentAuth?.token,
      });
      if (refreshed) {
        activePayload = { ...payload, session_id: refreshed.sessionId };
        response = await performStreamFetch(activePayload, refreshed.token);
      }
    }

    if (response.status === 404 || response.status === 405) {
      return await sendLegacyChatMessage(activePayload, controller.signal);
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

      if (frame.event === "part" && typeof parsed === "object" && parsed !== null) {
        const record = parsed as Record<string, unknown>;
        if (typeof record.text === "string" && record.text.trim()) {
          const citations = Array.isArray(record.citations)
            ? (record.citations as ChatCitation[])
            : undefined;
          onPartial?.({
            index: typeof record.index === "number" ? record.index : 0,
            handler: typeof record.handler === "string" ? record.handler : "",
            text: record.text.trim(),
            citations,
          });
        }
        return;
      }

      if (frame.event === "error") {
        const record =
          typeof parsed === "object" && parsed !== null
            ? (parsed as Record<string, unknown>)
            : null;
        const detail =
          record && typeof record.detail === "string" && record.detail.trim()
            ? record.detail
            : "Chat API stream error";
        const err = new Error(detail) as Error & { status?: number };
        if (
          record &&
          typeof record.status_code === "number" &&
          Number.isFinite(record.status_code)
        ) {
          err.status = record.status_code;
        }
        throw err;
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
  try {
    const currentAuth = getWidgetSession(workspaceId);
    const activeSid = currentAuth?.sessionId ?? sessionId;
    const doFetch = (sid: string, token?: string) => {
      const query = new URLSearchParams({ workspace_id: workspaceId, session_id: sid });
      return fetch(`${ENV.API_BASE_URL}/api/chat/notifications?${query}`, {
        headers: buildWidgetAuthHeaders(workspaceId, {}, token),
      });
    };

    let response = await doFetch(activeSid, currentAuth?.token);
    if (response.status === 401) {
      const refreshed = await bootstrapWidgetSession(workspaceId, {
        previousToken: currentAuth?.token,
      });
      if (refreshed) {
        response = await doFetch(refreshed.sessionId, refreshed.token);
      }
    }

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
  const currentAuth = getWidgetSession(workspaceId);
  const activeSid = currentAuth?.sessionId ?? sessionId;
  const doFetch = (sid: string, token?: string) => {
    const query = new URLSearchParams({ workspace_id: workspaceId, session_id: sid });
    return fetch(`${ENV.API_BASE_URL}/api/chat/updates?${query.toString()}`, {
      headers: buildWidgetAuthHeaders(workspaceId, {}, token),
    });
  };

  let response = await doFetch(activeSid, currentAuth?.token);
  if (response.status === 401) {
    const refreshed = await bootstrapWidgetSession(workspaceId, {
      previousToken: currentAuth?.token,
    });
    if (refreshed) {
      response = await doFetch(refreshed.sessionId, refreshed.token);
    }
  }

  if (!response.ok) {
    throw new Error(`Chat updates error: ${response.status} ${response.statusText}`);
  }
  const data = (await response.json()) as { updates?: ChatUpdate[] };
  return data.updates ?? [];
}

/**
 * GET /api/v1/chat/events: SSE push stream for ticket notifications and delivered review updates.
 */
export async function subscribeApiChatEvents(
  workspaceId: string,
  sessionId: string,
  onEvent: (event: ChatSessionEvent) => void,
  options: ChatEventsSubscribeOptions = {}
): Promise<void> {
  const { signal, onOpen, onError } = options;
  const currentAuth = getWidgetSession(workspaceId);
  const activeSid = currentAuth?.sessionId ?? sessionId;

  const doConnect = (sid: string, token?: string) => {
    const query = new URLSearchParams({ workspace_id: workspaceId, session_id: sid });
    return fetch(`${ENV.API_BASE_URL}/api/v1/chat/events?${query.toString()}`, {
      method: "GET",
      headers: buildWidgetAuthHeaders(
        workspaceId,
        { Accept: "text/event-stream" },
        token
      ),
      signal,
      cache: "no-store",
    });
  };

  try {
    let response = await doConnect(activeSid, currentAuth?.token);
    if (response.status === 401 && !signal?.aborted) {
      const refreshed = await bootstrapWidgetSession(workspaceId, {
        previousToken: currentAuth?.token,
      });
      if (refreshed && !signal?.aborted) {
        response = await doConnect(refreshed.sessionId, refreshed.token);
      }
    }

    if (!response.ok) {
      throw new SseHttpError(
        `Chat events SSE error: ${response.status} ${response.statusText}`,
        response.status
      );
    }

    if (!response.body) {
      return;
    }

    onOpen?.();

    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const { frames, remainder } = extractSseFrames(buffer);
      buffer = remainder;

      for (const frame of frames) {
        try {
          const parsed = JSON.parse(frame.data) as Record<string, unknown>;
          const eventType =
            typeof parsed.type === "string" ? parsed.type : frame.event;
          if (eventType === "connected") {
            onEvent({
              type: "connected",
              workspace_id: String(parsed.workspace_id ?? workspaceId),
              session_id: String(parsed.session_id ?? activeSid),
            });
          } else if (eventType === "notification" && typeof parsed.text === "string") {
            onEvent({
              type: "notification",
              notification_id: String(parsed.notification_id ?? ""),
              ticket_id: String(parsed.ticket_id ?? ""),
              text: parsed.text,
              created_at: String(parsed.created_at ?? ""),
            });
          } else if (
            eventType === "review_update" &&
            typeof parsed.review_id === "string" &&
            typeof parsed.reply === "string"
          ) {
            onEvent({
              type: "review_update",
              review_id: parsed.review_id,
              reply: parsed.reply,
              status: String(parsed.status ?? "approved"),
              timestamp: String(parsed.timestamp ?? ""),
              citations: Array.isArray(parsed.citations)
                ? (parsed.citations as ChatCitation[])
                : undefined,
            });
          }
        } catch {
          // Skip malformed SSE frame
        }
      }
    }
  } catch (err: unknown) {
    if (signal?.aborted) {
      return;
    }
    onError?.(err);
  }
}

/**
 * POST /api/chat/tickets: Khách hàng gửi yêu cầu hỗ trợ tạo ticket từ widget (W4).
 */
export async function createSupportTicketApi(
  payload: CreateSupportTicketPayload
): Promise<CreateSupportTicketResponse> {
  const currentAuth = getWidgetSession(payload.workspace_id);
  const doFetch = (reqPayload: CreateSupportTicketPayload, token?: string) =>
    fetch(`${ENV.API_BASE_URL}/api/chat/tickets`, {
      method: "POST",
      headers: buildWidgetAuthHeaders(
        reqPayload.workspace_id,
        { "Content-Type": "application/json" },
        token
      ),
      body: JSON.stringify(reqPayload),
    });

  const activePayload: CreateSupportTicketPayload = currentAuth
    ? { ...payload, session_id: currentAuth.sessionId }
    : payload;
  let response = await doFetch(activePayload, currentAuth?.token);

  if (response.status === 401) {
    const refreshed = await bootstrapWidgetSession(payload.workspace_id, {
      previousToken: currentAuth?.token,
    });
    if (refreshed) {
      response = await doFetch({ ...payload, session_id: refreshed.sessionId }, refreshed.token);
    }
  }

  if (!response.ok) {
    const errJson = await response.json().catch(() => ({}));
    const detail = errJson?.error?.detail || errJson?.detail || "Gửi yêu cầu hỗ trợ thất bại";
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }

  return await response.json();
}

/**
 * GET /api/chat/widget-config: Xác thực public key và domain allowlist trước khi nhúng (BizCare §6, de_tai_03 §1.5).
 * Lưu lại widget session token do backend cấp phát theo từng workspace.
 */
export async function fetchWidgetConfig(
  workspaceId: string,
  publicKey?: string,
  domain?: string,
  previousToken?: string
): Promise<WidgetConfigResponse> {
  registerWidgetBootstrap(workspaceId, { publicKey, domain });

  const query = new URLSearchParams({ workspace_id: workspaceId });
  if (publicKey) query.append("public_key", publicKey);
  if (domain) query.append("domain", domain);

  const headers: Record<string, string> = {};
  if (previousToken) {
    headers[WIDGET_SESSION_HEADER] = previousToken;
  }

  const response = await fetch(`${ENV.API_BASE_URL}/api/chat/widget-config?${query.toString()}`, {
    headers,
    cache: "no-store",
  });
  if (!response.ok) {
    const errJson = await response.json().catch(() => ({}));
    const detail = errJson?.error?.detail || errJson?.detail || "Không thể tải cấu hình bảo mật widget";
    throw new Error(typeof detail === "string" ? detail : `Lỗi ${response.status}: ${response.statusText}`);
  }

  const data = (await response.json()) as WidgetConfigResponse;
  if (data.session_token && data.session_id) {
    setWidgetSession({
      workspaceId: data.workspace_id || workspaceId,
      sessionId: data.session_id,
      token: data.session_token,
      expiresAt: data.session_expires_at,
    });
  }
  return data;
}
