import { ChatMessage, MessageSender } from "@/types";
import { CHAT_CONSTANTS } from "@/config/constants";

/** What is persisted so a chat can be restored after a reload or after the tab is closed */
export interface StoredChatSession {
  sessionId: string;
  messages: ChatMessage[];
  isOpen: boolean;
  /** Epoch milliseconds of the last save; older than SESSION_TTL_MS means the session has expired */
  savedAt?: number;
  /** Review IDs awaiting staff decision so polling resumes after reloads */
  pendingReviews?: string[];
  /** Number of unread async staff replies or ticket notifications received while minimized */
  unreadCount?: number;
}

const KEY_PREFIX = "bizcare:chat:";
const SENDERS: MessageSender[] = ["user", "agent", "system"];

/*
 * Persists the chat session in the browser's localStorage:
 * - survives reloads, closing the tab and restarting the browser, so the same session_id is sent
 *   again and the backend resumes the conversation from its LangGraph checkpoint;
 * - expires after CHAT_CONSTANTS.SESSION_TTL_MS without activity (shared computers);
 * - one key per workspace, so switching workspace never mixes histories;
 * - if the browser blocks storage (third-party cookies blocked, private mode...) the widget still
 *   works, it just does not persist. Accessing window.localStorage can throw, hence the try/catch.
 */

export function loadChatSession(workspaceId: string): StoredChatSession | null {
  try {
    const raw = window.localStorage.getItem(KEY_PREFIX + workspaceId);
    if (!raw) return null;
    const data: unknown = JSON.parse(raw);
    if (!isStoredChatSession(data)) return null;
    if (data.savedAt !== undefined && Date.now() - data.savedAt > CHAT_CONSTANTS.SESSION_TTL_MS) {
      window.localStorage.removeItem(KEY_PREFIX + workspaceId);
      return null;
    }
    return {
      ...data,
      messages: data.messages.map((m) =>
        m.status === "sending" ? { ...m, status: "error" } : m
      ),
      pendingReviews: data.pendingReviews ?? [],
      unreadCount: data.unreadCount ?? 0,
    };
  } catch {
    return null;
  }
}

export function saveChatSession(workspaceId: string, session: StoredChatSession): void {
  try {
    const trimmed: StoredChatSession = {
      ...session,
      messages: session.messages.slice(-CHAT_CONSTANTS.MAX_STORED_MESSAGES),
      savedAt: Date.now(),
    };
    window.localStorage.setItem(KEY_PREFIX + workspaceId, JSON.stringify(trimmed));
  } catch {
    // Blocked or quota exceeded: ignore, never break the widget
  }
}

/** Data read from the browser may have been edited by hand or come from an older version: validate it first */
export function isStoredChatSession(value: unknown): value is StoredChatSession {
  if (typeof value !== "object" || value === null) return false;
  const session = value as Record<string, unknown>;
  const hasValidPendingReviews =
    session.pendingReviews === undefined ||
    (Array.isArray(session.pendingReviews) &&
      session.pendingReviews.every((id) => typeof id === "string" && id.length > 0));
  const hasValidUnreadCount =
    session.unreadCount === undefined ||
    (typeof session.unreadCount === "number" &&
      Number.isInteger(session.unreadCount) &&
      session.unreadCount >= 0);

  return (
    typeof session.sessionId === "string" &&
    session.sessionId.length > 0 &&
    typeof session.isOpen === "boolean" &&
    (session.savedAt === undefined || typeof session.savedAt === "number") &&
    Array.isArray(session.messages) &&
    session.messages.every(isChatMessage) &&
    hasValidPendingReviews &&
    hasValidUnreadCount
  );
}

function isChatMessage(value: unknown): value is ChatMessage {
  if (typeof value !== "object" || value === null) return false;
  const message = value as Record<string, unknown>;
  return (
    typeof message.id === "string" &&
    typeof message.text === "string" &&
    typeof message.timestamp === "string" &&
    SENDERS.includes(message.sender as MessageSender)
  );
}
