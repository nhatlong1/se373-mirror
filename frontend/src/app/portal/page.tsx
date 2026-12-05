"use client";

import React, { useState, useEffect, useCallback, useRef } from "react";
import Link from "next/link";
import { User, WorkspaceInfo } from "@/types/auth";
import {
  DocumentError,
  IndexDocumentEntry,
  OperationEvent,
  OperationHandle,
} from "@/types/portal";
import { authService } from "@/services/authService";
import { portalKbService } from "@/services/portalKbService";
import { AuthModal } from "@/components/portal/AuthModal";
import { DocumentListView } from "@/components/portal/DocumentListView";
import { DocumentUploadModal } from "@/components/portal/DocumentUploadModal";
import { DocumentDetailDrawer } from "@/components/portal/DocumentDetailDrawer";
import { AssistantConfigPanel } from "@/components/portal/config/AssistantConfigPanel";
import { BusinessConfigPanel } from "@/components/portal/config/BusinessConfigPanel";
import { DashboardPanel } from "@/components/portal/config/DashboardPanel";
import { FanpagePanel } from "@/components/portal/config/FanpagePanel";
import { TraceExplorerPanel } from "@/components/portal/config/TraceExplorerPanel";
import { WidgetEmbedPanel } from "@/components/portal/config/WidgetEmbedPanel";
import {
  createInitialQueuedEvent,
  formatPortalStageLabel,
  isActiveOperationStatus,
  isNewerOperationEvent,
  isTerminalOperationStatus,
} from "@/components/portal/portalStatus";
import { Button } from "@/components/ui/Button";
import { AuroraBackground } from "@/components/ui/AuroraBackground";
import { SlidingTabs, SlidingTabItem } from "@/components/ui/SlidingTabs";
import { ToastItem, ToastStack } from "@/components/ui/ToastStack";
import { EmptyState } from "@/components/ui/EmptyState";
import { AccountPopover } from "@/components/auth/AccountPopover";

type BannerTone = "info" | "success" | "warning" | "error";

interface OperationBannerState {
  tone: BannerTone;
  message: string;
}

function formatTerminalBanner(ev: OperationEvent): OperationBannerState {
  const shortId = ev.op_id.slice(0, 8);
  const status = (ev.status || "").toUpperCase();
  const docLabel = ev.doc_id || shortId;

  if (status === "SUCCEEDED") {
    const versionSuffix = ev.version ? ` (v${ev.version})` : "";
    return {
      tone: "success",
      message: `Hoàn tất tác vụ ${shortId}: tài liệu '${docLabel}' đã index thành công${versionSuffix}.`,
    };
  }

  if (status === "UNCHANGED") {
    const versionSuffix = ev.version ? ` (v${ev.version})` : "";
    return {
      tone: "warning",
      message: `Tài liệu '${docLabel}' trùng nội dung với phiên bản hiện tại${versionSuffix} — hệ thống giữ nguyên và không index lại.`,
    };
  }

  if (status === "FAILED") {
    const stagePart = ev.failed_stage ? ` tại bước ${ev.failed_stage}` : "";
    const reason = ev.error?.message || "Không rõ nguyên nhân";
    return {
      tone: "error",
      message: `Index tài liệu '${docLabel}' thất bại${stagePart}: ${reason}`,
    };
  }

  if (status === "SKIPPED") {
    const reason = ev.error?.message || ev.stage;
    return {
      tone: "warning",
      message: `Tác vụ ${shortId} cho '${docLabel}' đã được bỏ qua (${reason}).`,
    };
  }

  return {
    tone: "warning",
    message: `Tác vụ ${shortId} cho '${docLabel}' đã bị hủy.`,
  };
}

/** Portal sections: knowledge base + configuration & connection block. */
type PortalTab = "kb" | "assistant" | "business" | "widget" | "fanpage" | "dashboard" | "traces";

const PORTAL_TABS: ReadonlyArray<{
  id: PortalTab;
  label: string;
  block: string;
  icon: React.ReactNode;
}> = [
  {
    id: "kb",
    label: "Tri thức",
    block: "Kho tri thức",
    icon: (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8} className="h-3.5 w-3.5">
        <path strokeLinecap="round" strokeLinejoin="round" d="M12 6.042A8.967 8.967 0 006 3.75c-1.052 0-2.062.18-3 .512v14.25A8.987 8.987 0 016 18c2.305 0 4.408.867 6 2.292m0-14.25a8.966 8.966 0 016-2.292c1.052 0 2.062.18 3 .512v14.25A8.987 8.987 0 0018 18a8.967 8.967 0 00-6 2.292m0-14.25v14.25" />
      </svg>
    ),
  },
  {
    id: "assistant",
    label: "Trợ lý",
    block: "Cấu hình trợ lý",
    icon: (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8} className="h-3.5 w-3.5">
        <path strokeLinecap="round" strokeLinejoin="round" d="M9.813 15.904L9 18.75l-.813-2.846a4.5 4.5 0 00-3.09-3.09L2.25 12l2.846-.813a4.5 4.5 0 003.09-3.09L9 5.25l.813 2.846a4.5 4.5 0 003.09 3.09L15.75 12l-2.846.813a4.5 4.5 0 00-3.09 3.09z" />
      </svg>
    ),
  },
  {
    id: "business",
    label: "Doanh nghiệp",
    block: "Cấu hình doanh nghiệp",
    icon: (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8} className="h-3.5 w-3.5">
        <path strokeLinecap="round" strokeLinejoin="round" d="M13.5 21v-7.5a.75.75 0 01.75-.75h3a.75.75 0 01.75.75V21m-4.5 0H2.36m11.14 0H18m0 0h3.64m-1.39 0V9.349m-16.5 11.65V9.35m0 0a3.001 3.001 0 003.75-.615A2.993 2.993 0 009.75 9.75c.896 0 1.7-.393 2.25-1.016a2.993 2.993 0 002.25 1.016c.896 0 1.7-.393 2.25-1.016a3.001 3.001 0 003.75.614m-16.5 0a3.004 3.004 0 01-.621-4.72L4.318 3.44A1.5 1.5 0 015.378 3h13.243a1.5 1.5 0 011.06.44l1.19 1.189a3 3 0 01-.621 4.72" />
      </svg>
    ),
  },
  {
    id: "widget",
    label: "Mã nhúng",
    block: "Mã nhúng widget",
    icon: (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8} className="h-3.5 w-3.5">
        <path strokeLinecap="round" strokeLinejoin="round" d="M17.25 6.75L22.5 12l-5.25 5.25m-10.5 0L1.5 12l5.25-5.25m7.5-3l-4.5 16.5" />
      </svg>
    ),
  },
  {
    id: "fanpage",
    label: "Fanpage",
    block: "Kết nối fanpage",
    icon: (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8} className="h-3.5 w-3.5">
        <path strokeLinecap="round" strokeLinejoin="round" d="M8 10.5h8m-8 4h5m8-2.5a8 8 0 11-3.6-6.67L21 4.5v5.25a8.001 8.001 0 01-4 5.75" />
      </svg>
    ),
  },
  {
    id: "dashboard",
    label: "Thống kê",
    block: "Thống kê vận hành",
    icon: (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8} className="h-3.5 w-3.5">
        <path strokeLinecap="round" strokeLinejoin="round" d="M3 13.125C3 12.504 3.504 12 4.125 12h2.25c.621 0 1.125.504 1.125 1.125v6.75C7.5 20.496 6.996 21 6.375 21h-2.25A1.125 1.125 0 013 19.875v-6.75zM9.75 8.625c0-.621.504-1.125 1.125-1.125h2.25c.621 0 1.125.504 1.125 1.125v11.25c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 01-1.125-1.125V8.625zM16.5 4.125c0-.621.504-1.125 1.125-1.125h2.25C20.496 3 21 3.504 21 4.125v15.75c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 01-1.125-1.125V4.125z" />
      </svg>
    ),
  },
  {
    id: "traces",
    label: "Tiến trình",
    block: "Tiến trình & kết quả",
    icon: (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8} className="h-3.5 w-3.5">
        <path strokeLinecap="round" strokeLinejoin="round" d="M21 21l-5.197-5.197m0 0A7.5 7.5 0 105.196 5.196a7.5 7.5 0 0010.607 10.607z" />
      </svg>
    ),
  },
];

const PORTAL_TAB_ITEMS: SlidingTabItem<PortalTab>[] = PORTAL_TABS.map((tab) => ({
  id: tab.id,
  label: (
    <span className="inline-flex items-center gap-1.5">
      {tab.icon}
      {tab.label}
    </span>
  ),
}));

function isPortalTab(value: string | null): value is PortalTab {
  return PORTAL_TABS.some((t) => t.id === value);
}

export default function PortalPage() {
  const [activeTab, setActiveTab] = useState<PortalTab>("kb");
  const [currentUser, setCurrentUser] = useState<User | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceInfo[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string>("");
  const [authModalOpen, setAuthModalOpen] = useState(false);

  // Documents & runtime index status state
  const [documents, setDocuments] = useState<IndexDocumentEntry[]>([]);
  const [latestOpsByDocId, setLatestOpsByDocId] = useState<
    Record<string, OperationEvent>
  >({});
  const [lastErrorsByDocId, setLastErrorsByDocId] = useState<
    Record<string, DocumentError>
  >({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Active modals / drawers
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [uploadLockedDocId, setUploadLockedDocId] = useState<string | null>(null);
  const [detailDocId, setDetailDocId] = useState<string | null>(null);

  // Multi-operation tracking & notifications
  const [opBanner, setOpBanner] = useState<OperationBannerState | null>(null);
  const [trackedOpIds, setTrackedOpIds] = useState<string[]>([]);

  const fetchSeqRef = useRef<number>(0);
  const sessionActiveOpsRef = useRef<Set<string>>(new Set());
  const notifiedTerminalOpsRef = useRef<Set<string>>(new Set());
  const latestEventsByOpIdRef = useRef<Map<string, OperationEvent>>(new Map());

  // Tab from the URL (?tab=traces) so a section can be linked / reloaded directly
  useEffect(() => {
    const tab = new URLSearchParams(window.location.search).get("tab");
    if (isPortalTab(tab)) setActiveTab(tab);
  }, []);

  const handleTabChange = (tab: PortalTab) => {
    setActiveTab(tab);
    const url = new URL(window.location.href);
    if (tab === "kb") url.searchParams.delete("tab");
    else url.searchParams.set("tab", tab);
    window.history.replaceState(null, "", url.toString());
  };

  // Initialize Auth from persisted session only (never auto-login hardcoded passwords)
  useEffect(() => {
    const user = authService.getCurrentUser();
    const token = authService.getToken();
    const storedWs = authService.getActiveWorkspaceId();

    if (user && token) {
      setCurrentUser(user);
      authService
        .getWorkspaces()
        .then((wsList) => {
          setWorkspaces(wsList);
          if (wsList.length === 0) {
            setActiveWorkspaceId("");
          } else if (wsList.some((w) => w.workspace_id === storedWs)) {
            setActiveWorkspaceId(storedWs);
          } else {
            setActiveWorkspaceId(wsList[0].workspace_id);
            authService.setActiveWorkspaceId(wsList[0].workspace_id);
          }
        })
        .catch(() => {
          authService.clearSession();
          setCurrentUser(null);
          setWorkspaces([]);
          setActiveWorkspaceId("");
          setAuthModalOpen(true);
        });
    } else {
      setAuthModalOpen(true);
    }
  }, []);

  // Fetch documents & hydrate persisted last_error for STORED documents
  const fetchDocuments = useCallback(async () => {
    if (!currentUser || currentUser.role !== "owner" || !activeWorkspaceId) {
      return;
    }
    const reqSeq = ++fetchSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const idx = await portalKbService.listDocuments(activeWorkspaceId);
      if (reqSeq !== fetchSeqRef.current) return;
      setDocuments(idx.documents);

      const storedDocs = idx.documents.filter(
        (d) => (d.state || "").toUpperCase() === "STORED"
      );
      if (storedDocs.length === 0) {
        setLastErrorsByDocId({});
        return;
      }

      const manifests = await Promise.all(
        storedDocs.map((d) =>
          portalKbService
            .getDocument(activeWorkspaceId, d.doc_id)
            .catch(() => null)
        )
      );
      if (reqSeq !== fetchSeqRef.current) return;

      const nextErrors: Record<string, DocumentError> = {};
      for (const manifest of manifests) {
        if (manifest && manifest.last_error) {
          nextErrors[manifest.doc_id] = manifest.last_error;
        }
      }
      setLastErrorsByDocId(nextErrors);
    } catch (err: unknown) {
      if (reqSeq !== fetchSeqRef.current) return;
      setError(
        err instanceof Error ? err.message : "Không thể tải danh sách tài liệu"
      );
    } finally {
      if (reqSeq === fetchSeqRef.current) {
        setLoading(false);
      }
    }
  }, [currentUser, activeWorkspaceId]);

  useEffect(() => {
    fetchDocuments();
  }, [fetchDocuments]);

  // Unified handler for incoming operation events (SSE + fallback polling)
  const handleOperationEvent = useCallback(
    (ev: OperationEvent) => {
      if (!activeWorkspaceId || ev.workspace_id !== activeWorkspaceId) {
        return;
      }

      const prevOpEv = latestEventsByOpIdRef.current.get(ev.op_id);
      if (isNewerOperationEvent(ev, prevOpEv)) {
        latestEventsByOpIdRef.current.set(ev.op_id, ev);
      }

      setLatestOpsByDocId((prev) => {
        const existing = prev[ev.doc_id];
        if (!isNewerOperationEvent(ev, existing)) {
          return prev;
        }
        return {
          ...prev,
          [ev.doc_id]: ev,
        };
      });

      if (isActiveOperationStatus(ev.status)) {
        sessionActiveOpsRef.current.add(ev.op_id);
        if ((ev.status || "").toUpperCase() === "RUNNING") {
          const stageLabel = formatPortalStageLabel(ev.stage);
          setOpBanner({
            tone: "info",
            message: `Đang xử lý index '${ev.doc_id}'${
              stageLabel ? ` (${stageLabel})` : ""
            }...`,
          });
        }
        return;
      }

      if (isTerminalOperationStatus(ev.status)) {
        setTrackedOpIds((prev) =>
          prev.includes(ev.op_id) ? prev.filter((id) => id !== ev.op_id) : prev
        );

        const wasObservedInSession = sessionActiveOpsRef.current.has(ev.op_id);
        if (
          wasObservedInSession &&
          !notifiedTerminalOpsRef.current.has(ev.op_id)
        ) {
          notifiedTerminalOpsRef.current.add(ev.op_id);
          sessionActiveOpsRef.current.delete(ev.op_id);
          setOpBanner(formatTerminalBanner(ev));
          fetchDocuments();
        }
      }
    },
    [activeWorkspaceId, fetchDocuments]
  );

  const handleOperationEventRef = useRef(handleOperationEvent);
  useEffect(() => {
    handleOperationEventRef.current = handleOperationEvent;
  }, [handleOperationEvent]);

  // Real-time SSE subscription to workspace operation events
  const currentUserId = currentUser?.user_id || "";
  const currentUserRole = currentUser?.role || "";

  useEffect(() => {
    if (!currentUserId || currentUserRole !== "owner" || !activeWorkspaceId) {
      return;
    }

    // Reset per-workspace runtime caches cleanly
    setLatestOpsByDocId({});
    setLastErrorsByDocId({});
    setTrackedOpIds([]);
    setOpBanner(null);
    sessionActiveOpsRef.current.clear();
    notifiedTerminalOpsRef.current.clear();
    latestEventsByOpIdRef.current.clear();

    const controller = new AbortController();
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let isDisposed = false;

    const scheduleReconnect = () => {
      if (isDisposed || controller.signal.aborted) return;
      if (reconnectTimer !== null) {
        clearTimeout(reconnectTimer);
      }
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        connect();
      }, 3000);
    };

    const connect = () => {
      if (isDisposed || controller.signal.aborted) return;
      portalKbService
        .subscribeWorkspaceEvents(
          activeWorkspaceId,
          (ev) => handleOperationEventRef.current(ev),
          {
            signal: controller.signal,
          }
        )
        .finally(() => {
          scheduleReconnect();
        });
    };

    connect();

    return () => {
      isDisposed = true;
      if (reconnectTimer !== null) {
        clearTimeout(reconnectTimer);
      }
      controller.abort();
    };
  }, [currentUserId, currentUserRole, activeWorkspaceId]);

  // Fallback polling ONLY while there are actively tracked in-flight operations
  useEffect(() => {
    if (
      !currentUserId ||
      currentUserRole !== "owner" ||
      !activeWorkspaceId ||
      trackedOpIds.length === 0
    ) {
      return;
    }

    const interval = setInterval(async () => {
      const currentOps = [...trackedOpIds];
      await Promise.all(
        currentOps.map(async (opId) => {
          try {
            const ev = await portalKbService.getOperation(
              activeWorkspaceId,
              opId
            );
            handleOperationEventRef.current(ev);
          } catch {
            // Stop polling evicted/unknown op IDs cleanly
            setTrackedOpIds((prev) => prev.filter((id) => id !== opId));
          }
        })
      );
    }, 2000);

    return () => clearInterval(interval);
  }, [currentUserId, currentUserRole, activeWorkspaceId, trackedOpIds]);

  const trackNewOperation = (
    handle: OperationHandle,
    initialMessage: string
  ) => {
    // Handle race where SSE already delivered the terminal event before HTTP 202 returned
    const alreadySeen = latestEventsByOpIdRef.current.get(handle.op_id);
    if (alreadySeen && isTerminalOperationStatus(alreadySeen.status)) {
      if (!notifiedTerminalOpsRef.current.has(handle.op_id)) {
        notifiedTerminalOpsRef.current.add(handle.op_id);
        setOpBanner(formatTerminalBanner(alreadySeen));
        fetchDocuments();
      }
      return;
    }

    sessionActiveOpsRef.current.add(handle.op_id);
    setTrackedOpIds((prev) =>
      prev.includes(handle.op_id) ? prev : [...prev, handle.op_id]
    );
    const initialEvent = createInitialQueuedEvent(handle);
    setLatestOpsByDocId((prev) => {
      const existing = prev[handle.doc_id];
      if (!isNewerOperationEvent(initialEvent, existing)) {
        return prev;
      }
      return {
        ...prev,
        [handle.doc_id]: initialEvent,
      };
    });
    setOpBanner({
      tone: "info",
      message: initialMessage,
    });
    fetchDocuments();
  };

  const handleWorkspaceChange = (wsId: string) => {
    setActiveWorkspaceId(wsId);
    authService.setActiveWorkspaceId(wsId);
  };

  const handleAuthSuccess = (user: User, wsList: WorkspaceInfo[]) => {
    setCurrentUser(user);
    setWorkspaces(wsList);
    if (wsList.length > 0) {
      const stillValid = wsList.some(
        (w) => w.workspace_id === activeWorkspaceId
      );
      const target = stillValid ? activeWorkspaceId : wsList[0].workspace_id;
      setActiveWorkspaceId(target);
      authService.setActiveWorkspaceId(target);
    } else {
      setActiveWorkspaceId("");
    }
  };

  const handleLogout = async () => {
    await authService.logout();
    setCurrentUser(null);
    setWorkspaces([]);
    setActiveWorkspaceId("");
    setDocuments([]);
    setLatestOpsByDocId({});
    setLastErrorsByDocId({});
    setTrackedOpIds([]);
    setOpBanner(null);
    sessionActiveOpsRef.current.clear();
    notifiedTerminalOpsRef.current.clear();
    latestEventsByOpIdRef.current.clear();
    setAuthModalOpen(true);
  };

  const handleUploadSuccess = (handle: OperationHandle) => {
    trackNewOperation(
      handle,
      `Tác vụ ${handle.op_id.slice(0, 8)} cho '${handle.doc_id}' đã được tiếp nhận, đang kiểm tra & index...`
    );
  };

  const handleReindex = async (docId: string) => {
    setError(null);
    try {
      const handle = await portalKbService.reindexDocument(
        activeWorkspaceId,
        docId
      );
      trackNewOperation(
        handle,
        `Đã gửi yêu cầu reindex cho '${docId}' (Tác vụ: ${handle.op_id.slice(0, 8)}).`
      );
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Reindex thất bại");
    }
  };

  const openNewUploadModal = () => {
    setUploadLockedDocId(null);
    setUploadModalOpen(true);
  };
  const openReplaceUploadModal = (docId: string) => {
    setUploadLockedDocId(docId);
    setUploadModalOpen(true);
  };
  const closeUploadModal = () => {
    setUploadModalOpen(false);
    setUploadLockedDocId(null);
  };

  const isForbiddenRole = currentUser && currentUser.role !== "owner";

  const toasts: ToastItem[] = opBanner
    ? [
        {
          id: `portal-op-${opBanner.tone}-${opBanner.message}`,
          tone: opBanner.tone,
          message: opBanner.message,
        },
      ]
    : [];

  return (
    <AuroraBackground>
      <div className="flex min-h-screen flex-col">
        <ToastStack toasts={toasts} onDismiss={() => setOpBanner(null)} />
        {/* Top bar: a quiet botanical-pine mark, like the Staff Inbox header. */}
        <header className="sticky top-0 z-40 border-b border-edgeHair bg-surface">
          <div className="mx-auto flex h-14 max-w-7xl items-center justify-between gap-3 px-4 sm:px-6">
            <div className="flex min-w-0 items-center gap-3">
              <Link
                href="/"
                className="flex items-center gap-2.5 text-[15px] font-semibold tracking-tight text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40 focus-visible:rounded"
              >
                <svg
                  aria-hidden="true"
                  viewBox="0 0 24 24"
                  fill="none"
                  className="h-5 w-5 shrink-0 text-accent"
                >
                  {/* A sprig: stem + two leaves, echoing the BizCare mark. */}
                  <path
                    d="M12 21V8m0 0c0-2.5 2-4.5 4.5-4.5 0 2.5-2 4.5-4.5 4.5Zm0 4c-2.2 0-4-1.8-4-4 2.2 0 4 1.8 4 4Z"
                    stroke="currentColor"
                    strokeWidth="1.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
                <span className="truncate">BizCare</span>
              </Link>
              <span className="hidden h-4 w-px bg-edgeHair sm:block" aria-hidden="true" />
              <span className="hidden min-w-0 truncate text-[13px] text-ink-mute sm:inline">
                Cổng doanh nghiệp · {PORTAL_TABS.find((t) => t.id === activeTab)?.block}
              </span>
              {trackedOpIds.length > 0 && (
                <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-accent/20 bg-accent-soft px-2 py-0.5 text-[10px] font-semibold text-accent-ink">
                  <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-accent motion-safe:animate-pulse" />
                  {trackedOpIds.length} tác vụ đang xử lý
                </span>
              )}
            </div>

            <div className="flex shrink-0 items-center gap-2 sm:gap-3">
              {/* Workspace selector dropdown */}
              {currentUser && currentUser.role === "owner" && (
                <div className="flex items-center gap-2">
                  <span className="hidden text-xs text-ink-mute lg:inline">
                    Không gian
                  </span>
                  <label className="relative">
                    <span className="sr-only">Chọn không gian làm việc</span>
                    <select
                      value={activeWorkspaceId}
                      onChange={(e) => handleWorkspaceChange(e.target.value)}
                      className="h-8 max-w-[13rem] cursor-pointer appearance-none rounded-lg border border-edgeHair bg-surface-subtle/60 py-1 pl-2.5 pr-8 text-[13px] font-medium text-ink hover:border-edgeStrong hover:bg-surface-subtle focus-visible:border-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/30"
                    >
                      {workspaces.map((ws) => (
                        <option key={ws.workspace_id} value={ws.workspace_id}>
                          {ws.name}
                        </option>
                      ))}
                    </select>
                    <svg
                      aria-hidden="true"
                      viewBox="0 0 20 20"
                      fill="none"
                      className="pointer-events-none absolute right-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-mute"
                    >
                      <path
                        d="m6 8 4 4 4-4"
                        stroke="currentColor"
                        strokeWidth="1.5"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                  </label>
                </div>
              )}

              {/* Auth info & Login button */}
              {currentUser ? (
                <AccountPopover
                  user={currentUser}
                  onLogout={handleLogout}
                  onNotify={(tone, message) => setOpBanner({ tone, message })}
                />
              ) : (
                <Button size="sm" onClick={() => setAuthModalOpen(true)}>
                  Đăng nhập
                </Button>
              )}

              <Link
                href="/"
                className="hidden rounded-lg px-2.5 py-1.5 text-xs font-medium text-ink-soft motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40 sm:inline-flex"
              >
                Về trang chủ
              </Link>
            </div>
          </div>
        </header>

        {/* Full-width section tab bar, directly below the top bar (mirrors Staff Inbox) */}
        {currentUser && !isForbiddenRole && activeWorkspaceId && (
          <nav aria-label="Các khối của Portal" className="border-b border-edgeHair bg-surface">
            <div className="mx-auto max-w-7xl px-4 sm:px-6">
              <SlidingTabs<PortalTab>
                tabs={PORTAL_TAB_ITEMS}
                activeId={activeTab}
                onChange={handleTabChange}
                ariaLabel="Các khối của Portal"
              />
            </div>
          </nav>
        )}

        {/* Main Content */}
        <main className="mx-auto w-full max-w-7xl flex-1 px-4 pb-12 pt-6 sm:px-6">
          {!currentUser ? (
            <EmptyState
              title="Đăng nhập để vào cổng doanh nghiệp"
              hint="Đăng nhập hoặc đăng ký tài khoản chủ doanh nghiệp để quản lý không gian làm việc và khối tri thức."
              className="mx-auto max-w-lg py-16"
              action={<Button onClick={() => setAuthModalOpen(true)}>Đăng nhập / Đăng ký doanh nghiệp</Button>}
            />
          ) : isForbiddenRole ? (
            <EmptyState
              title="Bạn không có quyền truy cập trang này"
              hint={`Cổng doanh nghiệp dành cho chủ doanh nghiệp để quản lý tài liệu và chính sách. Tài khoản của bạn mang vai trò '${currentUser.role}' nên không thể xem hoặc sửa kho tri thức.`}
              className="mx-auto max-w-lg py-16"
              action={
                <div className="flex flex-wrap justify-center gap-3">
                  <Button onClick={() => setAuthModalOpen(true)}>
                    Đăng nhập bằng tài khoản chủ doanh nghiệp
                  </Button>
                  <Link href="/staff/inbox">
                    <Button variant="outline">Chuyển sang Hộp thư nhân viên</Button>
                  </Link>
                </div>
              }
            />
          ) : !activeWorkspaceId ? (
            <EmptyState
              title="Chưa có không gian làm việc nào"
              hint="Tạo không gian đầu tiên cho doanh nghiệp của bạn để bắt đầu tải tài liệu tri thức."
              className="mx-auto max-w-lg py-16"
              action={<Button onClick={() => setAuthModalOpen(true)}>+ Tạo không gian mới</Button>}
            />
          ) : (
            <>
              {activeTab === "assistant" && <AssistantConfigPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
              {activeTab === "business" && <BusinessConfigPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
              {activeTab === "widget" && <WidgetEmbedPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
              {activeTab === "fanpage" && <FanpagePanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
              {activeTab === "dashboard" && <DashboardPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
              {activeTab === "traces" && <TraceExplorerPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}

              {activeTab === "kb" && (
                <>
                  {/* Document list */}
                  <DocumentListView
                    documents={documents}
                    latestOpsByDocId={latestOpsByDocId}
                    lastErrorsByDocId={lastErrorsByDocId}
                    loading={loading}
                    error={error}
                    onRefresh={fetchDocuments}
                    onOpenUpload={openNewUploadModal}
                    onSelectDoc={(docId) => setDetailDocId(docId)}
                    onUploadNewVersion={openReplaceUploadModal}
                    onReindexDoc={handleReindex}
                  />
                </>
              )}
            </>
          )}
        </main>
      </div>

      {/* S1 Auth Modal */}
      <AuthModal
        isOpen={authModalOpen}
        onClose={() => setAuthModalOpen(false)}
        currentUser={currentUser}
        workspaces={workspaces}
        activeWorkspaceId={activeWorkspaceId}
        onAuthSuccess={handleAuthSuccess}
        onWorkspaceChange={handleWorkspaceChange}
        onLogout={handleLogout}
      />

      {/* Upload Modal */}
      <DocumentUploadModal
        isOpen={uploadModalOpen}
        onClose={closeUploadModal}
        workspaceId={activeWorkspaceId}
        ownerUsername={currentUser?.username || "owner"}
        lockedDocId={uploadLockedDocId}
        onUploadSuccess={handleUploadSuccess}
      />

      {/* Document Detail Drawer */}
      <DocumentDetailDrawer
        isOpen={Boolean(detailDocId)}
        onClose={() => setDetailDocId(null)}
        workspaceId={activeWorkspaceId}
        docId={detailDocId}
        latestOp={detailDocId ? latestOpsByDocId[detailDocId] ?? null : null}
        onUploadNewVersionClick={(docId) => {
          setDetailDocId(null);
          openReplaceUploadModal(docId);
        }}
        onReindexClick={handleReindex}
      />
    </AuroraBackground>
  );
}
