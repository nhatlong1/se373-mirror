"use client";

import { useState, useCallback, useEffect, useMemo, useRef, useSyncExternalStore } from "react";
import {
  ChatCitation,
  ChatMessage,
  ChatRequestPayload,
  ChatSessionEvent,
  ChatUpdate,
  CreateSupportTicketResponse,
  MessageSender,
  QuickMenuItem,
  TicketNotificationPayload,
} from "@/types";
import { ENV } from "@/config/env";
import {
  CHAT_CONSTANTS,
  CHAT_TEXT,
  buildWelcomeMessage,
} from "@/config/constants";
import { PublicProfileOverride, getWorkspaceProfile, withPublicProfile } from "@/config/workspaces";
import { chatService } from "@/services/chatService";
import { ChatStreamPart } from "@/services/apiChatClient";
import { loadChatSession, saveChatSession, StoredChatSession } from "@/services/chatStorage";
import { createId } from "@/utils";
import { startVisibilityGuardedPoll } from "@/utils/visibilityPoll";
import { useSendMessage } from "./useSendMessage";
import { useSseSubscription } from "./useSseSubscription";

interface UseChatOptions {
  workspaceId?: string;
  initialSessionId?: string;
  initialSessionToken?: string;
  initialSessionExpiresAt?: string;
  publicKey?: string;
  hostDomain?: string;
  profileOverride?: PublicProfileOverride;
}

/** Câu hỏi khách gửi trong lúc trợ lý còn đang trả lời tin trước (chờ gửi lần lượt) */
export interface QueuedMessage {
  id: string;
  text: string;
}

const DEFAULT_CONFIRMATION_ACTIONS = ["Đồng ý", "Không đồng ý"];
const STREAM_SAVE_DEBOUNCE_MS = 1000;
const emptySubscribe = () => () => {};

interface CreateMessageExtras {
  status?: ChatMessage["status"];
  variant?: ChatMessage["variant"];
  relatedMessageId?: string;
  awaiting_confirmation?: boolean;
  confirmation_actions?: string[];
  ticket_id?: string;
  ticket_status?: string;
  review_status?: string;
}

function createMessage(
  sender: MessageSender,
  text: string,
  timestamp?: string,
  citations?: ChatCitation[],
  extras?: CreateMessageExtras
): ChatMessage {
  const isValidTime = timestamp !== undefined && !Number.isNaN(Date.parse(timestamp));
  const msg: ChatMessage = {
    id: createId(),
    sender,
    text,
    timestamp: isValidTime ? timestamp : new Date().toISOString(),
  };
  if (extras?.status) {
    msg.status = extras.status;
  }
  if (extras?.variant) {
    msg.variant = extras.variant;
  }
  if (extras?.relatedMessageId) {
    msg.relatedMessageId = extras.relatedMessageId;
  }
  if (citations && citations.length > 0) {
    msg.citations = citations;
  }
  if (extras?.awaiting_confirmation) {
    msg.awaiting_confirmation = true;
    msg.confirmation_actions =
      extras.confirmation_actions && extras.confirmation_actions.length > 0
        ? extras.confirmation_actions
        : DEFAULT_CONFIRMATION_ACTIONS;
  }
  if (extras?.ticket_id?.trim()) {
    msg.ticket_id = extras.ticket_id.trim();
  }
  if (extras?.ticket_status?.trim()) {
    msg.ticket_status = extras.ticket_status.trim();
  }
  if (extras?.review_status?.trim()) {
    msg.review_status = extras.review_status.trim();
  }
  return msg;
}

function clearSendingStatus(prev: ChatMessage[], messageId: string | null): ChatMessage[] {
  if (!messageId) return prev;
  let changed = false;
  const next = prev.map((m) => {
    if (m.id !== messageId || m.status !== "sending") return m;
    changed = true;
    const { status: _removed, ...rest } = m;
    void _removed;
    return rest;
  });
  return changed ? next : prev;
}

function clearPendingConfirmations(prev: ChatMessage[]): ChatMessage[] {
  let changed = false;
  const next = prev.map((m) => {
    if (!m.awaiting_confirmation) return m;
    changed = true;
    return { ...m, awaiting_confirmation: false };
  });
  return changed ? next : prev;
}

/** Join streamed multi-intent parts, hoisting any trailing 'Nguồn:' block to the end. */
function joinPartialParts(parts: ChatStreamPart[]): string {
  const bodies: string[] = [];
  const footers: string[] = [];
  for (const part of parts) {
    const text = (part.text || "").trim();
    if (!text) continue;
    let marker = "\n\nNguồn:\n";
    let idx = text.lastIndexOf(marker);
    if (idx === -1) {
      marker = "\nNguồn:\n";
      idx = text.lastIndexOf(marker);
    }
    if (idx !== -1) {
      const body = text.slice(0, idx).trim();
      const footer = text.slice(idx + marker.length - "Nguồn:\n".length).trim();
      if (body) bodies.push(body);
      if (footer && !footers.includes(footer)) footers.push(footer);
    } else {
      bodies.push(text);
    }
  }
  return [...bodies, ...footers].join("\n\n");
}

function mergePartialCitations(parts: ChatStreamPart[]): ChatCitation[] {
  const seen = new Set<string>();
  const merged: ChatCitation[] = [];
  for (const part of parts) {
    for (const cite of part.citations ?? []) {
      const key = `${cite.doc_id}:${cite.index}:${cite.title}`;
      if (seen.has(key)) continue;
      seen.add(key);
      merged.push(cite);
    }
  }
  return merged;
}

/**
 * Toàn bộ trạng thái của widget: phiên chat, tin nhắn, đóng/mở.
 * Trạng thái gửi tin nhắn (loading, success, error) được quản lý hoàn toàn
 * bởi TanStack Query mutation hook (`useSendMessage`).
 * The session is saved in localStorage per workspace, so it survives reloads and closing the tab (W3).
 */
export function useChat({
  workspaceId,
  initialSessionId,
  initialSessionToken,
  initialSessionExpiresAt,
  publicKey,
  hostDomain,
  profileOverride,
}: UseChatOptions = {}) {
  // Thiếu hoặc rỗng workspace_id → dùng workspace mặc định trong biến môi trường
  const resolvedWorkspaceId = workspaceId || ENV.DEFAULT_WORKSPACE_ID;
  // Built-in profile + what the owner set on the portal (greeting, name, hotline). Keyed by the JSON so a
  // new object with the same content does not restart the session effect below. No portal answer (root demo
  // page, mock mode) keeps the built-in profile as it is.
  const overrideKey = profileOverride ? JSON.stringify(profileOverride) : "";
  const workspace = useMemo(
    () => withPublicProfile(getWorkspaceProfile(resolvedWorkspaceId), overrideKey ? JSON.parse(overrideKey) : undefined),
    [resolvedWorkspaceId, overrideKey]
  );

  const [sessionId, setSessionId] = useState<string>("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isOpen, setIsOpen] = useState<boolean>(false);
  // false cho tới khi đã khôi phục (hoặc tạo mới) phiên trên trình duyệt
  const [isReady, setIsReady] = useState<boolean>(false);
  // Các lượt đang chờ nhân viên duyệt: còn thì widget hỏi backend định kỳ để nhận câu trả lời cuối
  const [pendingReviews, setPendingReviews] = useState<string[]>([]);
  // Số tin nhắn mới từ nhân viên/ticket đến khi khung chat đang thu nhỏ
  const [unreadCount, setUnreadCount] = useState<number>(0);
  // True khi phiên được khôi phục từ localStorage (hoặc truyền sẵn session_id) để chạy một lượt kiểm tra cập nhật khi mount
  const [isRestoredSession, setIsRestoredSession] = useState<boolean>(false);
  // Trạng thái modal gửi yêu cầu hỗ trợ tạo ticket (W4)
  const [supportModalOpen, setSupportModalOpen] = useState<boolean>(false);
  // Câu hỏi khách gửi trong lúc tin trước còn đang chờ trả lời → gửi lần lượt khi tin trước xong
  const [queuedMessages, setQueuedMessages] = useState<QueuedMessage[]>([]);

  // Ref song song với state để đọc giá trị mới nhất mà không tạo stale closure.
  // Mọi thay đổi đi qua setQueue() nên effect dequeue không bao giờ thấy hàng đợi cũ.
  const queuedMessagesRef = useRef<QueuedMessage[]>([]);
  const messagesRef = useRef<ChatMessage[]>(messages);
  const isOpenRef = useRef<boolean>(isOpen);
  const pendingReviewsRef = useRef<string[]>(pendingReviews);
  const isSendPendingRef = useRef<boolean>(false);
  const deliveredNotificationIdsRef = useRef<Set<string>>(new Set());
  const deliveredReviewIdsRef = useRef<Set<string>>(new Set());
  const [typingStatus, setTypingStatus] = useState<string | null>(null);
  // Đã đăng ký một lượt gửi (gọi mutate) mà promise chưa kết thúc → đừng gửi thêm.
  // Chặn gửi đúp khi StrictMode / effect chạy lại trước khi isPending cập nhật.
  const inFlightRef = useRef(false);
  // Giữ hàm reset của mutation để gọi trong onSettled (mutate chưa được khai báo ở thời điểm đó)
  const resetMutationStateRef = useRef<(() => void) | null>(null);
  // Controller của lượt gửi đang chạy → khách bấm "Dừng trả lời" thì abort request này.
  const abortControllerRef = useRef<AbortController | null>(null);
  // ID của tin nhắn người dùng đang gửi để cập nhật trạng thái sent / error khi hoàn tất.
  const activeUserMessageIdRef = useRef<string | null>(null);
  // ID bong bóng trợ lý đang nhận các phần trả lời nối tiếp (SSE `event: part`) để ghép gọn khi `done` về.
  const streamingAgentMessageIdRef = useRef<string | null>(null);
  const streamingPartsRef = useRef<ChatStreamPart[]>([]);
  // Deferred localStorage persistence refs during active streaming.
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const hasPendingSaveRef = useRef<boolean>(false);
  const latestSessionRef = useRef<{ workspaceId: string; session: StoredChatSession } | null>(null);

  const cancelPendingSave = useCallback(() => {
    if (saveTimerRef.current !== null) {
      clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
    hasPendingSaveRef.current = false;
  }, []);

  const flushPendingSave = useCallback(() => {
    if (saveTimerRef.current !== null) {
      clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
    if (!hasPendingSaveRef.current || !latestSessionRef.current) return;
    hasPendingSaveRef.current = false;
    const { workspaceId: wsId, session } = latestSessionRef.current;
    saveChatSession(wsId, session);
  }, []);

  const setQueue = useCallback(
    (next: QueuedMessage[] | ((prev: QueuedMessage[]) => QueuedMessage[])) => {
      const value = typeof next === "function" ? next(queuedMessagesRef.current) : next;
      queuedMessagesRef.current = value;
      setQueuedMessages(value);
    },
    []
  );

  // TanStack Query handles loading, success, and error lifecycle when calling the service API
  const sendMessageMutation = useSendMessage({
    onSuccess: (response) => {
      const activeId = activeUserMessageIdRef.current;
      activeUserMessageIdRef.current = null;
      const streamingId = streamingAgentMessageIdRef.current;
      streamingAgentMessageIdRef.current = null;
      streamingPartsRef.current = [];
      cancelPendingSave();
      setMessages((prev) => {
        const cleared = clearPendingConfirmations(prev).map((m) =>
          m.id === activeId && m.status !== "sent" ? { ...m, status: "sent" as const } : m
        );
        const finalMsg = createMessage(
          "agent",
          response.reply,
          response.timestamp,
          response.citations,
          {
            awaiting_confirmation: response.awaiting_confirmation,
            confirmation_actions: response.confirmation_actions,
          }
        );
        if (streamingId && cleared.some((m) => m.id === streamingId)) {
          return cleared.map((m) => (m.id === streamingId ? { ...finalMsg, id: streamingId } : m));
        }
        return [...cleared, finalMsg];
      });
      const reviewId = response.review_id;
      if (response.review_status === "pending" && reviewId) {
        setPendingReviews((prev) => (prev.includes(reviewId) ? prev : [...prev, reviewId]));
      }
    },
    onError: (error) => {
      const activeId = activeUserMessageIdRef.current;
      activeUserMessageIdRef.current = null;
      streamingAgentMessageIdRef.current = null;
      streamingPartsRef.current = [];
      // Khách chủ động dừng trả lời: interruptAnswer đã báo "Đã dừng trả lời." nên im lặng ở đây.
      if (error.name === "AbortError") {
        flushPendingSave();
        setMessages((prev) => clearSendingStatus(prev, activeId));
        return;
      }
      cancelPendingSave();
      const errObj = error as Error & { status?: number };
      let notice: string = CHAT_TEXT.SEND_ERROR;
      if (errObj.status === 429) {
        notice = errObj.message || "Bạn gửi tin nhắn quá nhanh. Vui lòng chờ một lát rồi thử lại nhé.";
      } else if (errObj.status === 422) {
        notice = `Tin nhắn vượt quá giới hạn tối đa ${CHAT_CONSTANTS.MAX_MESSAGE_LENGTH.toLocaleString("vi-VN")} ký tự hoặc không hợp lệ.`;
      }
      setMessages((prev) => [
        ...prev.map((m) => (m.id === activeId ? { ...m, status: "error" as const } : m)),
        createMessage("system", notice, undefined, undefined, {
          variant: "error",
          relatedMessageId: activeId ?? undefined,
        }),
      ]);
    },
    onSettled: () => {
      // Dù thành công hay lỗi: giải phóng lượt gửi để hàng đợi đi tiếp.
      // Lỗi vẫn hiển thị qua tin hệ thống trong khung chat, nên xoá trạng thái lỗi
      // để UI/input không bị kẹt sau một lần mạng trục trặc.
      inFlightRef.current = false;
      abortControllerRef.current = null;
      streamingAgentMessageIdRef.current = null;
      streamingPartsRef.current = [];
      setTypingStatus(null);
      resetMutationStateRef.current?.();
    },
  });

  const {
    mutate: mutateSendMessage,
    reset: resetSendMessage,
    isPending: isSendPending,
  } = sendMessageMutation;

  // Giữ tham chiếu mới nhất tới reset() (không tạo phụ thuộc vòng khi khai báo mutation)
  useEffect(() => {
    resetMutationStateRef.current = resetSendMessage;
  }, [resetSendMessage]);

  useEffect(() => {
    isSendPendingRef.current = isSendPending;
  }, [isSendPending]);

  const isHydrated = useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false
  );
  const sessionBootstrapKey = isHydrated
    ? JSON.stringify([
        resolvedWorkspaceId,
        initialSessionId ?? "",
        initialSessionToken ?? "",
        initialSessionExpiresAt ?? "",
        publicKey ?? "",
        hostDomain ?? "",
        overrideKey,
      ])
    : "";
  const [prevSessionBootstrapKey, setPrevSessionBootstrapKey] = useState("");
  if (sessionBootstrapKey && prevSessionBootstrapKey !== sessionBootstrapKey) {
    setPrevSessionBootstrapKey(sessionBootstrapKey);
    const existingAuth = chatService.getWidgetSession(resolvedWorkspaceId);
    const saved = loadChatSession(resolvedWorkspaceId);

    if (saved && existingAuth && saved.sessionId === existingAuth.sessionId) {
      setSessionId(saved.sessionId);
      setMessages(saved.messages);
      setIsOpen(saved.isOpen);
      setPendingReviews(saved.pendingReviews ?? []);
      setUnreadCount(saved.unreadCount ?? 0);
      setIsRestoredSession(true);
      setIsReady(true);
    } else if (saved && (!initialSessionId || saved.sessionId === initialSessionId)) {
      const resolvedSid = existingAuth?.sessionId || initialSessionId || saved.sessionId;
      setSessionId(resolvedSid);
      setMessages(saved.messages);
      setIsOpen(saved.isOpen);
      setPendingReviews(saved.pendingReviews ?? []);
      setUnreadCount(saved.unreadCount ?? 0);
      setIsRestoredSession(true);
      setIsReady(true);
    } else {
      const newId = existingAuth?.sessionId || initialSessionId || createId();
      const welcome = createMessage("agent", buildWelcomeMessage(workspace));
      setSessionId(newId);
      setMessages([welcome]);
      setIsOpen(false);
      setPendingReviews([]);
      setUnreadCount(0);
      setIsRestoredSession(Boolean(initialSessionId));
      setIsReady(true);
    }
  }

  // W3: Đăng ký bootstrap và đồng bộ token phiên widget từ host/embed.
  useEffect(() => {
    chatService.registerWidgetBootstrap(resolvedWorkspaceId, {
      publicKey: publicKey || workspace.publicKey,
      domain: hostDomain,
    });

    const existingAuth = chatService.getWidgetSession(resolvedWorkspaceId);
    const saved = loadChatSession(resolvedWorkspaceId);

    if (saved && existingAuth && saved.sessionId === existingAuth.sessionId) {
      return;
    }

    if (initialSessionToken && initialSessionId) {
      chatService.setWidgetSession({
        workspaceId: resolvedWorkspaceId,
        sessionId: initialSessionId,
        token: initialSessionToken,
        expiresAt: initialSessionExpiresAt,
      });
    }
  }, [
    resolvedWorkspaceId,
    initialSessionId,
    initialSessionToken,
    initialSessionExpiresAt,
    publicKey,
    hostDomain,
    workspace,
  ]);

  // Keep sessionId synchronized when apiChatClient refreshes or bootstraps a new signed widget session.
  useEffect(() => {
    return chatService.onWidgetSessionChange((auth) => {
      if (auth.workspaceId === resolvedWorkspaceId && auth.sessionId) {
        setSessionId((prev) => (prev === auth.sessionId ? prev : auth.sessionId));
      }
    });
  }, [resolvedWorkspaceId]);

  // If no widget session token is cached yet in non-mock mode (e.g. root demo page), bootstrap once.
  useEffect(() => {
    if (!isReady || ENV.USE_MOCK) return;
    if (chatService.getWidgetSession(resolvedWorkspaceId)) return;
    void chatService.bootstrapWidgetSession(resolvedWorkspaceId, {
      publicKey: publicKey || workspace.publicKey,
      domain: hostDomain,
    });
  }, [isReady, resolvedWorkspaceId, publicKey, hostDomain, workspace.publicKey]);

  // Keep refs synchronized so callbacks, SSE, and fallback polling read latest state.
  useEffect(() => {
    messagesRef.current = messages;
  }, [messages]);

  useEffect(() => {
    isOpenRef.current = isOpen;
  }, [isOpen]);

  useEffect(() => {
    pendingReviewsRef.current = pendingReviews;
  }, [pendingReviews]);

  const applyNotifications = useCallback((notes: TicketNotificationPayload[]) => {
    const fresh = notes.filter((n) => {
      if (!n.notification_id) return true;
      if (deliveredNotificationIdsRef.current.has(n.notification_id)) return false;
      deliveredNotificationIdsRef.current.add(n.notification_id);
      return true;
    });
    if (fresh.length === 0) return;
    setMessages((prev) => [
      ...prev,
      ...fresh.map((n) =>
        createMessage("agent", n.text, n.created_at, undefined, {
          ticket_id: n.ticket_id,
        })
      ),
    ]);
    if (!isOpenRef.current) {
      setUnreadCount((prev) => prev + fresh.length);
    }
  }, []);

  const applyReviewUpdates = useCallback((updates: ChatUpdate[]) => {
    const fresh = updates.filter((u) => {
      if (!u.review_id) return true;
      if (deliveredReviewIdsRef.current.has(u.review_id)) return false;
      deliveredReviewIdsRef.current.add(u.review_id);
      return true;
    });
    if (fresh.length === 0) return;
    setMessages((prev) => [
      ...prev,
      ...fresh.map((u) =>
        createMessage("agent", u.reply, u.timestamp, u.citations, {
          review_status: u.status,
        })
      ),
    ]);
    const done = new Set(fresh.map((u) => u.review_id));
    setPendingReviews((prev) => prev.filter((id) => !done.has(id)));
    if (!isOpenRef.current) {
      setUnreadCount((prev) => prev + fresh.length);
    }
  }, []);

  const shouldStream =
    isReady && Boolean(sessionId) && !ENV.USE_MOCK && (isOpen || pendingReviews.length > 0);

  // Real-time SSE push stream: open ONLY while widget is expanded or has pending staff reviews.
  const { connected: effectiveSseConnected } = useSseSubscription({
    enabled: shouldStream && typeof chatService.subscribeEvents === "function",
    subscriptionKey: `${resolvedWorkspaceId}:${sessionId}`,
    subscribe: ({ signal, onOpen, onError, isActive }) =>
      chatService.subscribeEvents(
        resolvedWorkspaceId,
        sessionId,
        (event: ChatSessionEvent) => {
          if (!isActive()) return;
          if (event.type === "notification") {
            applyNotifications([event]);
          } else if (event.type === "review_update") {
            applyReviewUpdates([event]);
          }
        },
        { signal, onOpen, onError }
      ),
    onReconnect: ({ isActive }) => {
      void chatService
        .fetchNotifications(resolvedWorkspaceId, sessionId)
        .then((notes) => {
          if (isActive()) applyNotifications(notes);
        })
        .catch(() => {});
      if (pendingReviewsRef.current.length > 0) {
        void chatService
          .fetchUpdates(resolvedWorkspaceId, sessionId)
          .then((updates) => {
            if (isActive()) applyReviewUpdates(updates);
          })
          .catch(() => {});
      }
    },
  });

  // Fallback notification polling ONLY while widget is active (open or pending review) AND SSE is disconnected.
  useEffect(() => {
    if (!shouldStream || effectiveSseConnected) return;
    let cancelled = false;
    const stop = startVisibilityGuardedPoll(async () => {
      const notes = await chatService.fetchNotifications(resolvedWorkspaceId, sessionId);
      if (!cancelled) {
        applyNotifications(notes);
      }
    }, CHAT_CONSTANTS.NOTIFICATION_POLL_MS);
    return () => {
      cancelled = true;
      stop();
    };
  }, [shouldStream, effectiveSseConnected, resolvedWorkspaceId, sessionId, applyNotifications]);

  // W3: Lưu lại mỗi khi phiên thay đổi (survives reloads).
  // Trong lúc đang stream (`onPartial`), trì hoãn ghi localStorage bằng debounce để tránh
  // JSON.stringify + setItem đồng bộ ở mỗi chunk; mọi thay đổi khác lưu ngay lập tức.
  useEffect(() => {
    if (!isReady) return;
    if (
      hasPendingSaveRef.current &&
      latestSessionRef.current &&
      latestSessionRef.current.workspaceId !== resolvedWorkspaceId
    ) {
      flushPendingSave();
    }
    const snapshot: StoredChatSession = {
      sessionId,
      messages,
      isOpen,
      pendingReviews,
      unreadCount,
    };
    latestSessionRef.current = { workspaceId: resolvedWorkspaceId, session: snapshot };

    if (streamingAgentMessageIdRef.current !== null) {
      hasPendingSaveRef.current = true;
      if (saveTimerRef.current !== null) {
        clearTimeout(saveTimerRef.current);
      }
      saveTimerRef.current = setTimeout(() => {
        saveTimerRef.current = null;
        flushPendingSave();
      }, STREAM_SAVE_DEBOUNCE_MS);
      return;
    }

    cancelPendingSave();
    saveChatSession(resolvedWorkspaceId, snapshot);
  }, [
    isReady,
    resolvedWorkspaceId,
    sessionId,
    messages,
    isOpen,
    pendingReviews,
    unreadCount,
    cancelPendingSave,
    flushPendingSave,
  ]);

  // Flush any pending deferred streaming write when the page hides or the hook unmounts.
  useEffect(() => {
    const handlePageHide = () => {
      flushPendingSave();
    };
    const handleVisibilityChange = () => {
      if (document.visibilityState === "hidden") {
        flushPendingSave();
      }
    };
    window.addEventListener("pagehide", handlePageHide);
    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      window.removeEventListener("pagehide", handlePageHide);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      flushPendingSave();
    };
  }, [flushPendingSave]);

  // One-shot catch-up on restored session mount so returning customers receive replies/notifications missed while away.
  useEffect(() => {
    if (!isReady || !sessionId || !isRestoredSession || ENV.USE_MOCK) return;
    let cancelled = false;
    const checkUpdatesOnMount = async () => {
      try {
        const updates = await chatService.fetchUpdates(resolvedWorkspaceId, sessionId);
        if (!cancelled) {
          applyReviewUpdates(updates);
        }
      } catch {
        // Mạng chập chờn: lần hỏi sau thử lại, không báo lỗi cho khách
      }
      try {
        const notes = await chatService.fetchNotifications(resolvedWorkspaceId, sessionId);
        if (!cancelled) {
          applyNotifications(notes);
        }
      } catch {
        // Ignore transient network errors
      }
    };
    void checkUpdatesOnMount();
    return () => {
      cancelled = true;
    };
  }, [
    isReady,
    sessionId,
    resolvedWorkspaceId,
    isRestoredSession,
    applyReviewUpdates,
    applyNotifications,
  ]);

  // Fallback review polling ONLY while reviews are pending AND SSE is disconnected.
  useEffect(() => {
    if (
      !isReady ||
      !sessionId ||
      ENV.USE_MOCK ||
      pendingReviews.length === 0 ||
      effectiveSseConnected
    ) {
      return;
    }
    let cancelled = false;
    const stop = startVisibilityGuardedPoll(async () => {
      try {
        const updates = await chatService.fetchUpdates(resolvedWorkspaceId, sessionId);
        if (!cancelled) {
          applyReviewUpdates(updates);
        }
      } catch {
        // Mạng chập chờn: lần hỏi sau thử lại, không báo lỗi cho khách
      }
    }, CHAT_CONSTANTS.REVIEW_POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      stop();
    };
  }, [
    isReady,
    sessionId,
    resolvedWorkspaceId,
    pendingReviews.length,
    effectiveSseConnected,
    applyReviewUpdates,
  ]);

  const sendMessage = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      if (!trimmed || !isReady) return;

      // Trợ lý còn đang trả lời tin trước → xếp câu hỏi vào hàng đợi thay vì bỏ mất
      if (isSendPendingRef.current || inFlightRef.current) {
        setQueue((prev) => [...prev, { id: createId(), text: trimmed }]);
        return;
      }

      // Optimistically display the user's message with "sending" status; confirmations clear only on success
      const userMsg = createMessage("user", trimmed, undefined, undefined, { status: "sending" });
      activeUserMessageIdRef.current = userMsg.id;
      setMessages((prev) => [...prev, userMsg]);
      inFlightRef.current = true;

      const payload: ChatRequestPayload = {
        workspace_id: resolvedWorkspaceId,
        session_id: sessionId,
        message: trimmed,
      };

      // TanStack Query executes the service call and transitions states (loading -> success / error)
      const controller = new AbortController();
      abortControllerRef.current = controller;
      streamingAgentMessageIdRef.current = null;
      streamingPartsRef.current = [];
      setTypingStatus(null);
      mutateSendMessage({
        payload,
        signal: controller.signal,
        onStatus: ({ message }) => setTypingStatus(message),
        onPartial: (part) => {
          if (abortControllerRef.current !== controller) return;
          const prevParts = streamingPartsRef.current;
          const nextParts = prevParts.some((p) => p.index === part.index)
            ? prevParts.map((p) => (p.index === part.index ? part : p))
            : [...prevParts, part];
          streamingPartsRef.current = nextParts;

          const combinedText = joinPartialParts(nextParts);
          if (!combinedText) return;
          const combinedCitations = mergePartialCitations(nextParts);

          const activeUserId = activeUserMessageIdRef.current;
          const existingAgentId = streamingAgentMessageIdRef.current;
          if (!existingAgentId) {
            const partialMsg = createMessage("agent", combinedText, undefined, combinedCitations);
            streamingAgentMessageIdRef.current = partialMsg.id;
            setMessages((prev) => [
              ...clearPendingConfirmations(prev).map((m) =>
                m.id === activeUserId ? { ...m, status: "sent" as const } : m
              ),
              partialMsg,
            ]);
          } else {
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== existingAgentId) return m;
                const updated: ChatMessage = { ...m, text: combinedText };
                if (combinedCitations.length > 0) {
                  updated.citations = combinedCitations;
                }
                return updated;
              })
            );
          }
        },
      });
    },
    [resolvedWorkspaceId, sessionId, isReady, mutateSendMessage, setQueue]
  );

  // Khách bấm "Thử lại" trên tin nhắn lỗi: xoá bong bóng lỗi + thông báo lỗi đi kèm và gửi lại nội dung gốc.
  const retryMessage = useCallback(
    (messageId: string) => {
      if (!isReady) return;
      const target = messagesRef.current.find(
        (m) => m.id === messageId && m.sender === "user" && m.status === "error"
      );
      if (!target) return;

      setMessages((prev) => {
        const targetIndex = prev.findIndex((m) => m.id === messageId);
        if (targetIndex === -1) return prev;
        const nextMsg = prev[targetIndex + 1];
        const fallbackPairedNoticeId =
          nextMsg &&
          nextMsg.sender === "system" &&
          nextMsg.variant === "error" &&
          !nextMsg.relatedMessageId
            ? nextMsg.id
            : null;
        return prev.filter(
          (m) =>
            m.id !== messageId &&
            m.relatedMessageId !== messageId &&
            m.id !== fallbackPairedNoticeId
        );
      });

      sendMessage(target.text);
    },
    [isReady, sendMessage]
  );

  // Khách bấm "Dừng trả lời": huỷ lượt đang chạy và báo nhẹ trong khung chat.
  // Câu hỏi đang xếp hàng vẫn được gửi tiếp ngay sau đó (onSettled giải phóng inFlightRef).
  const interruptAnswer = useCallback(() => {
    const activeId = activeUserMessageIdRef.current;
    activeUserMessageIdRef.current = null;
    streamingAgentMessageIdRef.current = null;
    streamingPartsRef.current = [];
    cancelPendingSave();
    const controller = abortControllerRef.current;
    abortControllerRef.current = null;
    inFlightRef.current = false;
    setTypingStatus(null);
    if (controller) controller.abort();
    resetSendMessage();
    setMessages((prev) => [
      ...clearSendingStatus(prev, activeId),
      createMessage("system", "Đã dừng trả lời.", undefined, undefined, { variant: "info" }),
    ]);
  }, [resetSendMessage, cancelPendingSave]);

  // Gửi tiếp câu hỏi đang chờ ngay khi lượt trước kết thúc (thành công hay lỗi).
  // Guard `inFlightRef` đảm bảo chỉ một tin được gửi tại một thời điểm, kể cả dưới StrictMode.
  useEffect(() => {
    if (!isReady || sendMessageMutation.isPending || inFlightRef.current) return;
    const [next, ...rest] = queuedMessagesRef.current;
    if (!next) return;
    setQueue(rest);
    sendMessage(next.text);
  }, [isReady, sendMessageMutation.isPending, queuedMessages, sendMessage, setQueue]);

  // Cho phép khách bỏ một câu hỏi khỏi hàng đợi trước khi nó được gửi
  const removeQueuedMessage = useCallback(
    (id: string) => {
      setQueue((prev) => prev.filter((item) => item.id !== id));
    },
    [setQueue]
  );

  // W2 Popup Telegram: Xử lý chọn nút trả lời fix cứng (trả lời ngay, không qua regex phân tích)
  const selectQuickMenuItem = useCallback(
    (item: QuickMenuItem) => {
      if (!isReady) return;
      if (item.action === "open_support_ticket") {
        setSupportModalOpen(true);
        return;
      }
      if (item.answer) {
        setMessages((prev) => [
          ...clearPendingConfirmations(prev),
          createMessage("user", item.label),
          createMessage("agent", item.answer!),
        ]);
        return;
      }
      // ask_agent vẫn được gửi khi trợ lý đang bận: sendMessage tự xếp vào hàng đợi
      if (item.action === "ask_agent") {
        sendMessage(item.agentPrompt || item.label);
      }
    },
    [isReady, sendMessage]
  );

  // W4: Nút Gặp nhân viên mở form yêu cầu hỗ trợ tạo ticket
  const requestHumanEscalation = useCallback(() => {
    setSupportModalOpen(true);
  }, []);

  // Xử lý sau khi tạo ticket thành công (W4)
  const handleSupportTicketCreated = useCallback(
    (res: CreateSupportTicketResponse) => {
      const trimmedMessage = res.message?.trim();
      const trimmedTicketId = res.ticket_id?.trim();
      const fallbackMessage = trimmedTicketId
        ? `Dạ, yêu cầu hỗ trợ của anh/chị đã được ghi nhận với mã #${trimmedTicketId}. Nhân viên CSKH sẽ liên hệ lại trong thời gian sớm nhất ạ.`
        : "Dạ, yêu cầu hỗ trợ của anh/chị đã được ghi nhận. Nhân viên CSKH sẽ liên hệ lại trong thời gian sớm nhất ạ.";
      const confirmNotice = createMessage(
        "agent",
        trimmedMessage || fallbackMessage,
        res.created_at,
        undefined,
        {
          ticket_id: trimmedTicketId,
          ticket_status: res.status,
        }
      );
      setMessages((prev) => [...prev, confirmNotice]);
    },
    []
  );

  // W3: Khởi tạo phiên mới khi khách hàng muốn xóa lịch sử cũ
  const startNewChat = useCallback(() => {
    // Abort any in-flight answer so a stale reply from the old chat never leaks in.
    activeUserMessageIdRef.current = null;
    streamingAgentMessageIdRef.current = null;
    streamingPartsRef.current = [];
    cancelPendingSave();
    const controller = abortControllerRef.current;
    abortControllerRef.current = null;
    inFlightRef.current = false;
    setTypingStatus(null);
    if (controller) controller.abort();
    resetSendMessage();
    const newId = createId();
    setSessionId(newId);
    // Xoá mọi câu hỏi còn xếp hàng, lượt chờ duyệt và số tin chưa đọc của phiên cũ
    setQueue([]);
    setPendingReviews([]);
    setUnreadCount(0);
    setIsRestoredSession(false);
    const welcome = createMessage("agent", buildWelcomeMessage(workspace));
    setMessages([welcome]);
    saveChatSession(resolvedWorkspaceId, {
      sessionId: newId,
      messages: [welcome],
      isOpen: true,
      pendingReviews: [],
      unreadCount: 0,
    });
  }, [workspace, resolvedWorkspaceId, setQueue, resetSendMessage, cancelPendingSave]);

  const openChat = useCallback(() => {
    isOpenRef.current = true;
    setIsOpen(true);
    setUnreadCount(0);
  }, []);
  const closeChat = useCallback(() => {
    isOpenRef.current = false;
    setIsOpen(false);
  }, []);

  const errorMessage = sendMessageMutation.error
    ? sendMessageMutation.error instanceof Error
      ? sendMessageMutation.error.message
      : String(sendMessageMutation.error)
    : null;

  return {
    workspace,
    workspaceId: resolvedWorkspaceId,
    sessionId,
    messages,
    isOpen,
    isReady,
    // States managed by TanStack Query:
    isLoading: sendMessageMutation.isPending, // loading state (đang gửi/chờ phản hồi)
    typingStatus,
    isPending: sendMessageMutation.isPending,
    isSuccess: sendMessageMutation.isSuccess, // success state (gọi API thành công)
    isError: sendMessageMutation.isError,     // error state (gọi API thành công/thất bại)
    error: errorMessage,
    mutationError: sendMessageMutation.error,
    status: sendMessageMutation.status,       // 'idle' | 'pending' | 'error' | 'success'
    data: sendMessageMutation.data,           // latest API response payload
    resetError: sendMessageMutation.reset,    // helper to reset mutation state
    sendMessage,
    retryMessage,
    interruptAnswer,
    selectQuickMenuItem,
    queuedMessages,
    removeQueuedMessage,
    requestHumanEscalation,
    openChat,
    closeChat,
    startNewChat,
    supportModalOpen,
    setSupportModalOpen,
    handleSupportTicketCreated,
    sendMessageMutation,
    pendingReviews,
    unreadCount,
  };
}
