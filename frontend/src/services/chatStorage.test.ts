import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CHAT_CONSTANTS } from "@/config/constants";
import {
  isStoredChatSession,
  loadChatSession,
  saveChatSession,
  StoredChatSession,
} from "./chatStorage";

const WORKSPACE_ID = "moc-mien-florist";
const STORAGE_KEY = `bizcare:chat:${WORKSPACE_ID}`;

const SAMPLE_MESSAGE = {
  id: "msg-1",
  sender: "agent" as const,
  text: "Xin chào anh/chị!",
  timestamp: "2026-12-23T10:00:00.000Z",
};

describe("chatStorage", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("saves and loads pendingReviews and unreadCount", () => {
    const session: StoredChatSession = {
      sessionId: "sess-123",
      messages: [SAMPLE_MESSAGE],
      isOpen: false,
      pendingReviews: ["rev-1", "rev-2"],
      unreadCount: 3,
    };

    saveChatSession(WORKSPACE_ID, session);
    const loaded = loadChatSession(WORKSPACE_ID);

    expect(loaded).not.toBeNull();
    expect(loaded?.sessionId).toBe("sess-123");
    expect(loaded?.pendingReviews).toEqual(["rev-1", "rev-2"]);
    expect(loaded?.unreadCount).toBe(3);
    expect(loaded?.savedAt).toEqual(expect.any(Number));
  });

  it("hydrates older stored sessions lacking pendingReviews and unreadCount with safe defaults", () => {
    const legacyPayload = {
      sessionId: "legacy-sess",
      messages: [SAMPLE_MESSAGE],
      isOpen: true,
      savedAt: Date.now(),
    };
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(legacyPayload));

    expect(isStoredChatSession(legacyPayload)).toBe(true);
    const loaded = loadChatSession(WORKSPACE_ID);
    expect(loaded).not.toBeNull();
    expect(loaded?.sessionId).toBe("legacy-sess");
    expect(loaded?.pendingReviews).toEqual([]);
    expect(loaded?.unreadCount).toBe(0);
  });

  it("rejects malformed pendingReviews or unreadCount values", () => {
    const base = {
      sessionId: "sess-valid",
      messages: [SAMPLE_MESSAGE],
      isOpen: false,
      savedAt: Date.now(),
    };

    expect(isStoredChatSession({ ...base, pendingReviews: "rev-1" })).toBe(false);
    expect(isStoredChatSession({ ...base, pendingReviews: [123] })).toBe(false);
    expect(isStoredChatSession({ ...base, pendingReviews: [""] })).toBe(false);
    expect(isStoredChatSession({ ...base, unreadCount: -1 })).toBe(false);
    expect(isStoredChatSession({ ...base, unreadCount: 1.5 })).toBe(false);
    expect(isStoredChatSession({ ...base, unreadCount: "2" })).toBe(false);

    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ ...base, pendingReviews: ["ok", 42] })
    );
    expect(loadChatSession(WORKSPACE_ID)).toBeNull();
  });

  it("drops expired sessions beyond SESSION_TTL_MS", () => {
    const expired = {
      sessionId: "expired-sess",
      messages: [SAMPLE_MESSAGE],
      isOpen: false,
      savedAt: Date.now() - CHAT_CONSTANTS.SESSION_TTL_MS - 1000,
      pendingReviews: ["rev-old"],
      unreadCount: 1,
    };
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(expired));

    expect(loadChatSession(WORKSPACE_ID)).toBeNull();
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it("fails safely without throwing when browser storage is blocked", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("SecurityError: storage blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });

    expect(loadChatSession(WORKSPACE_ID)).toBeNull();
    expect(() =>
      saveChatSession(WORKSPACE_ID, {
        sessionId: "sess-safe",
        messages: [SAMPLE_MESSAGE],
        isOpen: false,
        pendingReviews: ["rev-1"],
        unreadCount: 1,
      })
    ).not.toThrow();
  });
});
