"use client";
import { BarChart3, BookOpen, ChevronDown, Code2, MessagesSquare, Search, Sparkles, Store, Users } from "lucide-react";
import { BizCareIcon } from "@/components/ui/BizCareIcon";
import { ConsoleSwitcher } from "@/components/ui/ConsoleSwitcher";

import React, { useState, useEffect, useCallback, useId, useRef, useSyncExternalStore } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { User, WorkspaceInfo } from "@/types/auth";
import {
  DocumentError,
  IndexDocumentEntry,
  OperationEvent,
  OperationHandle,
} from "@/types/portal";
import { authService } from "@/services/authService";
import {
  MAX_DOCUMENT_ERRORS_BATCH_SIZE,
  portalKbService,
} from "@/services/portalKbService";
import { useSseSubscription } from "@/hooks/useSseSubscription";
import { startVisibilityGuardedPoll } from "@/utils/visibilityPoll";
import { AuthModal, AuthTab } from "@/components/portal/AuthModal";
import { DocumentEditorModal } from "@/components/portal/DocumentEditorModal";
import { DocumentListView } from "@/components/portal/DocumentListView";
import { KnowledgeQueryPanel } from "@/components/portal/KnowledgeQueryPanel";
import { DocumentUploadModal } from "@/components/portal/DocumentUploadModal";
import { DirectoryIngestModal } from "@/components/portal/DirectoryIngestModal";
import { DocumentDetailDrawer } from "@/components/portal/DocumentDetailDrawer";
import { AssistantConfigPanel } from "@/components/portal/config/AssistantConfigPanel";
import { BusinessConfigPanel } from "@/components/portal/config/BusinessConfigPanel";
import { DashboardPanel } from "@/components/portal/config/DashboardPanel";
import { FanpagePanel } from "@/components/portal/config/FanpagePanel";
import { StaffManagementPanel } from "@/components/portal/config/StaffManagementPanel";
import { TraceExplorerPanel } from "@/components/portal/config/TraceExplorerPanel";
import { WidgetEmbedPanel } from "@/components/portal/config/WidgetEmbedPanel";
import {
  StickySaveBar,
  UnsavedChangesDialog,
  UnsavedChangesProvider,
  useUnsavedChanges,
} from "@/components/portal/config/unsavedChanges";
import {
  OperationBannerState,
  applyOperationEventToDocuments,
  createInitialQueuedEvent,
  formatActiveOperationsBanner,
  formatTerminalOperationBanner,
  isActiveOperationStatus,
  isNewerOperationEvent,
  isTerminalOperationStatus,
} from "@/components/portal/portalStatus";
import { Button, buttonClasses } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { AuroraBackground } from "@/components/ui/AuroraBackground";
import {
  SlidingTabs,
  SlidingTabItem,
  getSlidingTabId,
  getSlidingTabPanelId,
} from "@/components/ui/SlidingTabs";
import { SkipLink } from "@/components/ui/SkipLink";
import { ToastItem, ToastStack, ToastTone, useToasts } from "@/components/ui/ToastStack";
import { Spinner } from "@/components/ui/Spinner";
import { EmptyState } from "@/components/ui/EmptyState";
import { AccountPopover } from "@/components/auth/AccountPopover";
import { workspaceLabel } from "@/config/portalLabels";

/** Portal sections: knowledge base + configuration & connection block. */
type PortalTab = "kb" | "assistant" | "business" | "staff" | "widget" | "fanpage" | "dashboard" | "traces";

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
      <BookOpen className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
    ),
  },
  {
    id: "assistant",
    label: "Trợ lý",
    block: "Cấu hình trợ lý",
    icon: (
      <Sparkles className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
    ),
  },
  {
    id: "business",
    label: "Doanh nghiệp",
    block: "Cấu hình doanh nghiệp",
    icon: (
      <Store className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
    ),
  },
  {
    id: "staff",
    label: "Nhân viên",
    block: "Quản lý nhân viên (Staff)",
    icon: (
      <Users className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
    ),
  },
  {
    id: "widget",
    label: "Mã nhúng",
    block: "Mã nhúng widget",
    icon: (
      <Code2 className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
    ),
  },
  {
    id: "fanpage",
    label: "Fanpage",
    block: "Kết nối fanpage",
    icon: (
      <MessagesSquare className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
    ),
  },
  {
    id: "dashboard",
    label: "Thống kê",
    block: "Thống kê vận hành",
    icon: (
      <BarChart3 className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
    ),
  },
  {
    id: "traces",
    label: "Tiến trình",
    block: "Tiến trình & kết quả",
    icon: (
      <Search className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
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

const ACTIVE_OP_TOAST_ID = "portal-active-op";
const FETCH_DEBOUNCE_MS = 300;
const FETCH_MAX_WAIT_MS = 1500;
const FALLBACK_POLL_CONCURRENCY = 4;
const emptySubscribe = () => () => {};

function getUrlPortalTab(): PortalTab | null {
  const tab = new URLSearchParams(window.location.search).get("tab");
  return isPortalTab(tab) ? tab : null;
}

function isPortalTab(value: string | null): value is PortalTab {
  return PORTAL_TABS.some((t) => t.id === value);
}

type PendingNavigation =
  | { type: "tab"; tab: PortalTab; traceRunId?: string | null }
  | { type: "workspace"; wsId: string };

type PendingPortalConfirm =
  | { type: "rollback"; docId: string; version: number }
  | { type: "retract"; docId: string }
  | { type: "delete"; docId: string; state?: string }
  | { type: "cancelOp"; opId: string };

export default function PortalPage() {
  return (
    <UnsavedChangesProvider>
      <PortalPageContent />
    </UnsavedChangesProvider>
  );
}

function PortalPageContent() {
  const router = useRouter();
  const tabsIdPrefix = useId();
  const { hasUnsavedChanges, canSave, isSaving, saveAll, resetAll } = useUnsavedChanges();
  const [selectedTab, setSelectedTab] = useState<PortalTab | null>(null);
  const [selectedTraceRunId, setSelectedTraceRunId] = useState<string | null>(null);
  const urlTab = useSyncExternalStore(emptySubscribe, getUrlPortalTab, () => null);
  const activeTab: PortalTab = selectedTab ?? urlTab ?? "kb";
  const isKbTab = activeTab === "kb";
  const isKbTabRef = useRef<boolean>(isKbTab);
  useEffect(() => {
    isKbTabRef.current = isKbTab;
  }, [isKbTab]);
  const isHydrated = useSyncExternalStore(emptySubscribe, () => true, () => false);
  const [pendingNav, setPendingNav] = useState<PendingNavigation | null>(null);
  const [currentUser, setCurrentUser] = useState<User | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceInfo[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string>("");
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [authModalInitialTab, setAuthModalInitialTab] = useState<AuthTab>("login");
  const [isAuthReady, setIsAuthReady] = useState(false);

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
  const [directoryIngestOpen, setDirectoryIngestOpen] = useState(false);
  const [reconciling, setReconciling] = useState(false);
  const [detailDocId, setDetailDocId] = useState<string | null>(null);
  const [editingDoc, setEditingDoc] = useState<{
    docId: string;
    activeVersion: number;
    latestVersion: number;
  } | null>(null);
  const [pendingConfirm, setPendingConfirm] = useState<PendingPortalConfirm | null>(null);
  const [deletingDocIds, setDeletingDocIds] = useState<Record<string, boolean>>({});

  const openAuthModal = useCallback((tab: AuthTab = "login") => {
    setAuthModalInitialTab(tab);
    setAuthModalOpen(true);
  }, []);

  // Multi-operation tracking & notifications
  const [activeOpBanner, setActiveOpBanner] = useState<OperationBannerState | null>(null);
  const {
    toasts: alertToasts,
    push: pushAlertToast,
    dismiss: dismissAlertToast,
    clear: clearAlertToasts,
  } = useToasts();
  const [trackedOpIds, setTrackedOpIds] = useState<string[]>([]);

  const pushPortalAlert = useCallback(
    (tone: ToastTone, message: string) => {
      pushAlertToast(tone, message, { persistent: tone === "error" });
    },
    [pushAlertToast]
  );

  const handleDismissToast = useCallback(
    (id: string) => {
      if (id === ACTIVE_OP_TOAST_ID) {
        setActiveOpBanner(null);
        return;
      }
      dismissAlertToast(id);
    },
    [dismissAlertToast]
  );

  const fetchSeqRef = useRef<number>(0);
  const fetchAbortControllerRef = useRef<AbortController | null>(null);
  const fetchDebounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const fetchMaxWaitTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sseConnectedRef = useRef<boolean>(false);
  const requestedErrorDocIdsRef = useRef<Set<string>>(new Set());
  const sessionActiveOpsRef = useRef<Set<string>>(new Set());
  const notifiedTerminalOpsRef = useRef<Set<string>>(new Set());
  const latestEventsByOpIdRef = useRef<Map<string, OperationEvent>>(new Map());
  const latestEventsByDocIdRef = useRef<Map<string, OperationEvent>>(new Map());

  const applyTabChange = useCallback((tab: PortalTab, traceRunId?: string | null) => {
    setSelectedTraceRunId(tab === "traces" ? (traceRunId ?? null) : null);
    setSelectedTab(tab);
    const url = new URL(window.location.href);
    if (tab === "kb") url.searchParams.delete("tab");
    else url.searchParams.set("tab", tab);
    window.history.replaceState(null, "", url.toString());
  }, []);

  const handleTabChange = (tab: PortalTab, traceRunId?: string | null) => {
    if (tab === activeTab && !traceRunId) return;
    if (hasUnsavedChanges) {
      setPendingNav({ type: "tab", tab, traceRunId: traceRunId ?? null });
      return;
    }
    applyTabChange(tab, traceRunId);
  };

  const handleOpenTraceRun = (runId: string) => {
    handleTabChange("traces", runId);
  };

  // Hydrate persisted auth session synchronously on client mount (without setState in useEffect)
  const [authInitialized, setAuthInitialized] = useState(false);
  const [shouldFetchInitialWorkspaces, setShouldFetchInitialWorkspaces] = useState(false);
  const [staffRedirectPending, setStaffRedirectPending] = useState(false);
  if (isHydrated && !authInitialized) {
    setAuthInitialized(true);
    const user = authService.getCurrentUser();
    const token = authService.getToken();
    if (token) {
      if (user?.role === "staff") {
        setStaffRedirectPending(true);
      } else {
        if (user) {
          setCurrentUser(user);
        }
        setShouldFetchInitialWorkspaces(true);
      }
    } else {
      setAuthModalInitialTab("login");
      setAuthModalOpen(true);
      setIsAuthReady(true);
    }
  }

  // Initialize live user profile + workspaces or redirect staff from persisted session
  useEffect(() => {
    if (staffRedirectPending) {
      router.replace("/staff/inbox");
      return;
    }
    if (!shouldFetchInitialWorkspaces) return;
    let cancelled = false;
    let redirected = false;
    const storedWs = authService.getActiveWorkspaceId();
    Promise.all([authService.getMe(), authService.getWorkspaces()])
      .then(([liveUser, wsList]) => {
        if (cancelled) return;
        setCurrentUser(liveUser);
        if (liveUser.role === "staff") {
          redirected = true;
          router.replace("/staff/inbox");
          return;
        }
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
        if (cancelled) return;
        authService.clearSession();
        setCurrentUser(null);
        setWorkspaces([]);
        setActiveWorkspaceId("");
        openAuthModal("login");
      })
      .finally(() => {
        if (!cancelled && !redirected) {
          setIsAuthReady(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [staffRedirectPending, shouldFetchInitialWorkspaces, openAuthModal, router]);

  const cancelScheduledFetch = useCallback(() => {
    if (fetchDebounceTimerRef.current !== null) {
      clearTimeout(fetchDebounceTimerRef.current);
      fetchDebounceTimerRef.current = null;
    }
    if (fetchMaxWaitTimerRef.current !== null) {
      clearTimeout(fetchMaxWaitTimerRef.current);
      fetchMaxWaitTimerRef.current = null;
    }
  }, []);

  // Fetch documents & hydrate persisted last_error only for has_error STORED documents via bounded batch endpoint
  const fetchDocumentsAsync = useCallback(() => {
    if (!currentUser || currentUser.role !== "owner" || !activeWorkspaceId) {
      return Promise.resolve();
    }
    fetchAbortControllerRef.current?.abort();
    const controller = new AbortController();
    fetchAbortControllerRef.current = controller;

    const reqSeq = ++fetchSeqRef.current;
    return portalKbService
      .listDocuments(activeWorkspaceId, { signal: controller.signal })
      .then((idx) => {
        if (controller.signal.aborted || reqSeq !== fetchSeqRef.current) return;
        setError(null);
        setDocuments(idx.documents);

        const erroredDocIds = idx.documents
          .filter(
            (d) =>
              d.has_error === true &&
              (d.state || "").toUpperCase() === "STORED"
          )
          .map((d) => d.doc_id);
        requestedErrorDocIdsRef.current = new Set();

        if (erroredDocIds.length === 0) {
          setLastErrorsByDocId({});
          return;
        }

        const batchIds = erroredDocIds.slice(0, MAX_DOCUMENT_ERRORS_BATCH_SIZE);
        for (const id of batchIds) {
          requestedErrorDocIdsRef.current.add(id);
        }

        return portalKbService
          .getDocumentErrors(activeWorkspaceId, batchIds)
          .catch(() => ({} as Record<string, DocumentError>))
          .then((nextErrors) => {
            if (controller.signal.aborted || reqSeq !== fetchSeqRef.current) return;
            setLastErrorsByDocId(nextErrors);
          });
      })
      .catch((err: unknown) => {
        if (
          controller.signal.aborted ||
          (err instanceof DOMException && err.name === "AbortError") ||
          reqSeq !== fetchSeqRef.current
        ) {
          return;
        }
        setError(
          err instanceof Error ? err.message : "Không thể tải danh sách tài liệu"
        );
      })
      .finally(() => {
        if (fetchAbortControllerRef.current === controller) {
          fetchAbortControllerRef.current = null;
        }
        if (reqSeq === fetchSeqRef.current) {
          setLoading(false);
        }
      });
  }, [currentUser, activeWorkspaceId]);

  const scheduleFetchDocuments = useCallback(() => {
    if (
      !isKbTab ||
      !currentUser ||
      currentUser.role !== "owner" ||
      !activeWorkspaceId
    ) {
      return;
    }
    if (fetchDebounceTimerRef.current !== null) {
      clearTimeout(fetchDebounceTimerRef.current);
      fetchDebounceTimerRef.current = null;
    }
    const flush = () => {
      cancelScheduledFetch();
      void fetchDocumentsAsync();
    };
    fetchDebounceTimerRef.current = setTimeout(flush, FETCH_DEBOUNCE_MS);
    if (fetchMaxWaitTimerRef.current === null) {
      fetchMaxWaitTimerRef.current = setTimeout(flush, FETCH_MAX_WAIT_MS);
    }
  }, [isKbTab, currentUser, activeWorkspaceId, cancelScheduledFetch, fetchDocumentsAsync]);

  const scheduleFetchDocumentsRef = useRef(scheduleFetchDocuments);
  useEffect(() => {
    scheduleFetchDocumentsRef.current = scheduleFetchDocuments;
  }, [scheduleFetchDocuments]);

  const handleVisibleErroredDocIdsChange = useCallback(
    (visibleDocIds: string[]) => {
      if (!currentUser || currentUser.role !== "owner" || !activeWorkspaceId) {
        return;
      }
      const pendingIds = visibleDocIds
        .filter((id) => !requestedErrorDocIdsRef.current.has(id))
        .slice(0, MAX_DOCUMENT_ERRORS_BATCH_SIZE);
      if (pendingIds.length === 0) {
        return;
      }
      for (const id of pendingIds) {
        requestedErrorDocIdsRef.current.add(id);
      }
      const reqSeq = fetchSeqRef.current;
      void portalKbService
        .getDocumentErrors(activeWorkspaceId, pendingIds)
        .catch(() => ({} as Record<string, DocumentError>))
        .then((errors) => {
          if (reqSeq !== fetchSeqRef.current) return;
          if (Object.keys(errors).length === 0) return;
          setLastErrorsByDocId((prev) => ({ ...prev, ...errors }));
        });
    },
    [currentUser, activeWorkspaceId]
  );

  const fetchDocuments = useCallback(async () => {
    if (!currentUser || currentUser.role !== "owner" || !activeWorkspaceId) {
      return;
    }
    cancelScheduledFetch();
    setLoading(true);
    setError(null);
    await fetchDocumentsAsync();
  }, [currentUser, activeWorkspaceId, cancelScheduledFetch, fetchDocumentsAsync]);

  const docsFetchKey =
    isKbTab && currentUser && currentUser.role === "owner" && activeWorkspaceId
      ? `${currentUser.user_id}:${activeWorkspaceId}`
      : "";
  const [prevDocsFetchKey, setPrevDocsFetchKey] = useState(docsFetchKey);
  if (prevDocsFetchKey !== docsFetchKey) {
    setPrevDocsFetchKey(docsFetchKey);
    if (docsFetchKey) {
      setLoading(true);
      setError(null);
    }
  }

  useEffect(() => {
    if (!docsFetchKey) return;
    void fetchDocumentsAsync();
    return () => {
      cancelScheduledFetch();
      fetchAbortControllerRef.current?.abort();
      fetchAbortControllerRef.current = null;
    };
  }, [docsFetchKey, cancelScheduledFetch, fetchDocumentsAsync]);

  const getActiveSessionEvents = useCallback((): OperationEvent[] => {
    const active: OperationEvent[] = [];
    for (const [opId, opEv] of latestEventsByOpIdRef.current.entries()) {
      if (sessionActiveOpsRef.current.has(opId) && isActiveOperationStatus(opEv.status)) {
        active.push(opEv);
      }
    }
    return active;
  }, []);

  // Unified handler for incoming operation events (SSE + fallback polling)
  const handleOperationEvent = useCallback(
    (ev: OperationEvent) => {
      if (!activeWorkspaceId || ev.workspace_id !== activeWorkspaceId) {
        return;
      }

      const prevOpEv = latestEventsByOpIdRef.current.get(ev.op_id);
      const isNewerForOp = isNewerOperationEvent(ev, prevOpEv);
      if (isNewerForOp) {
        latestEventsByOpIdRef.current.set(ev.op_id, ev);
      }

      const prevDocEv = latestEventsByDocIdRef.current.get(ev.doc_id);
      const isNewerForDoc = isNewerOperationEvent(ev, prevDocEv);
      if (isNewerForDoc) {
        latestEventsByDocIdRef.current.set(ev.doc_id, ev);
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

      if (
        isNewerForOp &&
        isNewerForDoc &&
        (ev.document_entry || ev.doc_state || ev.version != null)
      ) {
        setDocuments((prev) => applyOperationEventToDocuments(prev, ev, prevDocEv));
      }

      const upperStatus = (ev.status || "").toUpperCase();
      const resolvedDocState = (
        ev.document_entry?.state ||
        ev.doc_state ||
        ""
      ).toUpperCase();
      if (
        isNewerForOp &&
        isNewerForDoc &&
        upperStatus === "FAILED" &&
        (ev.error || ev.document_entry?.has_error)
      ) {
        setLastErrorsByDocId((prev) => ({
          ...prev,
          [ev.doc_id]: {
            stage: ev.failed_stage || ev.stage,
            message: ev.error?.message || "Index tài liệu thất bại",
            at: ev.at,
          },
        }));
      } else if (
        isNewerForOp &&
        isNewerForDoc &&
        upperStatus === "SUCCEEDED" &&
        resolvedDocState === "ACTIVE"
      ) {
        setLastErrorsByDocId((prev) => {
          if (!(ev.doc_id in prev)) return prev;
          const next = { ...prev };
          delete next[ev.doc_id];
          return next;
        });
      }

      if (isActiveOperationStatus(ev.status)) {
        sessionActiveOpsRef.current.add(ev.op_id);
        if (upperStatus === "RUNNING") {
          const nextBanner = formatActiveOperationsBanner(
            getActiveSessionEvents(),
            ev
          );
          if (nextBanner) {
            setActiveOpBanner(nextBanner);
          }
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
          const terminalBanner = formatTerminalOperationBanner(
            ev,
            sessionActiveOpsRef.current.size
          );
          pushPortalAlert(terminalBanner.tone, terminalBanner.message);
          const remainingActive = getActiveSessionEvents();
          setActiveOpBanner(
            remainingActive.length > 0
              ? formatActiveOperationsBanner(remainingActive)
              : null
          );
          if (!sseConnectedRef.current || !ev.document_entry) {
            scheduleFetchDocuments();
          }
        }
      }
    },
    [
      activeWorkspaceId,
      getActiveSessionEvents,
      pushPortalAlert,
      scheduleFetchDocuments,
    ]
  );

  const handleOperationEventRef = useRef(handleOperationEvent);
  useEffect(() => {
    handleOperationEventRef.current = handleOperationEvent;
  }, [handleOperationEvent]);

  // Real-time SSE subscription to workspace operation events
  const currentUserId = currentUser?.user_id || "";
  const currentUserRole = currentUser?.role || "";
  const sseSessionKey =
    currentUserId && currentUserRole === "owner" && activeWorkspaceId
      ? `${currentUserId}:${activeWorkspaceId}`
      : "";
  const [prevSseSessionKey, setPrevSseSessionKey] = useState(sseSessionKey);
  if (prevSseSessionKey !== sseSessionKey) {
    setPrevSseSessionKey(sseSessionKey);
    if (sseSessionKey) {
      setLatestOpsByDocId({});
      setLastErrorsByDocId({});
      setTrackedOpIds([]);
      setActiveOpBanner(null);
      clearAlertToasts();
    }
  }

  useEffect(() => {
    if (!sseSessionKey) {
      return;
    }
    sessionActiveOpsRef.current.clear();
    notifiedTerminalOpsRef.current.clear();
    latestEventsByOpIdRef.current.clear();
    latestEventsByDocIdRef.current.clear();
    sseConnectedRef.current = false;

    return () => {
      sseConnectedRef.current = false;
    };
  }, [sseSessionKey]);

  const hasTrackedOps = trackedOpIds.length > 0;
  const trackedOpIdsRef = useRef<string[]>(trackedOpIds);
  useEffect(() => {
    trackedOpIdsRef.current = trackedOpIds;
  }, [trackedOpIds]);

  const { connected: sseConnected } = useSseSubscription({
    enabled: Boolean(sseSessionKey) && (isKbTab || hasTrackedOps),
    subscriptionKey: sseSessionKey || null,
    subscribe: ({ signal, onOpen, onError, isActive }) =>
      portalKbService.subscribeWorkspaceEvents(
        activeWorkspaceId,
        (ev) => {
          if (isActive()) {
            handleOperationEventRef.current(ev);
          }
        },
        { signal, onOpen, onError }
      ),
    onOpen: () => {
      sseConnectedRef.current = true;
    },
    onReconnect: () => {
      if (isKbTabRef.current) {
        scheduleFetchDocumentsRef.current();
      }
    },
    onDisconnect: () => {
      sseConnectedRef.current = false;
    },
  });

  // Fallback polling ONLY while there are actively tracked in-flight operations, SSE is disconnected,
  // the browser tab is visible, and no previous poll batch is still in flight.
  useEffect(() => {
    if (
      !currentUserId ||
      currentUserRole !== "owner" ||
      !activeWorkspaceId ||
      !hasTrackedOps ||
      sseConnected
    ) {
      return;
    }

    let cancelled = false;
    const stopPoll = startVisibilityGuardedPoll(async () => {
      const currentOps = [...trackedOpIdsRef.current];
      if (currentOps.length === 0) {
        return;
      }

      let nextIndex = 0;
      const runWorker = async () => {
        while (!cancelled) {
          const currentIndex = nextIndex;
          if (currentIndex >= currentOps.length) {
            return;
          }
          nextIndex += 1;
          const opId = currentOps[currentIndex];
          try {
            const ev = await portalKbService.getOperation(
              activeWorkspaceId,
              opId
            );
            if (!cancelled) {
              handleOperationEventRef.current(ev);
            }
          } catch {
            // Stop polling evicted/unknown op IDs cleanly
            if (!cancelled) {
              setTrackedOpIds((prev) => prev.filter((id) => id !== opId));
            }
          }
        }
      };

      const workerCount = Math.min(FALLBACK_POLL_CONCURRENCY, currentOps.length);
      await Promise.all(Array.from({ length: workerCount }, () => runWorker()));
    }, 2000);

    return () => {
      cancelled = true;
      stopPoll();
    };
  }, [currentUserId, currentUserRole, activeWorkspaceId, hasTrackedOps, sseConnected]);

  const trackNewOperation = (
    handle: OperationHandle,
    initialMessage: string
  ) => {
    // Handle race where SSE already delivered the terminal event before HTTP 202 returned
    const alreadySeen = latestEventsByOpIdRef.current.get(handle.op_id);
    if (alreadySeen && isTerminalOperationStatus(alreadySeen.status)) {
      if (!notifiedTerminalOpsRef.current.has(handle.op_id)) {
        notifiedTerminalOpsRef.current.add(handle.op_id);
        const terminalBanner = formatTerminalOperationBanner(
          alreadySeen,
          sessionActiveOpsRef.current.size
        );
        pushPortalAlert(terminalBanner.tone, terminalBanner.message);
        if (!sseConnectedRef.current || !alreadySeen.document_entry) {
          scheduleFetchDocuments();
        }
      }
      return;
    }

    sessionActiveOpsRef.current.add(handle.op_id);
    setTrackedOpIds((prev) =>
      prev.includes(handle.op_id) ? prev : [...prev, handle.op_id]
    );
    const initialEvent = createInitialQueuedEvent(handle);
    if (isNewerOperationEvent(initialEvent, alreadySeen)) {
      latestEventsByOpIdRef.current.set(handle.op_id, initialEvent);
    }
    const prevDocEv = latestEventsByDocIdRef.current.get(handle.doc_id);
    if (isNewerOperationEvent(initialEvent, prevDocEv)) {
      latestEventsByDocIdRef.current.set(handle.doc_id, initialEvent);
    }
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
    const activeEvents = getActiveSessionEvents();
    if (activeEvents.length > 1) {
      const summaryBanner = formatActiveOperationsBanner(
        activeEvents,
        initialEvent
      );
      if (summaryBanner) {
        setActiveOpBanner(summaryBanner);
      }
    } else {
      setActiveOpBanner({
        tone: "info",
        message: initialMessage,
      });
    }
    if (!sseConnectedRef.current) {
      scheduleFetchDocuments();
    }
  };

  const applyWorkspaceChange = useCallback((wsId: string) => {
    setSelectedTraceRunId(null);
    setActiveWorkspaceId(wsId);
    authService.setActiveWorkspaceId(wsId);
  }, []);

  const handleWorkspaceChange = (wsId: string) => {
    if (wsId === activeWorkspaceId) return;
    if (hasUnsavedChanges) {
      setPendingNav({ type: "workspace", wsId });
      return;
    }
    applyWorkspaceChange(wsId);
  };

  const executePendingNav = useCallback(
    (nav: PendingNavigation) => {
      if (nav.type === "tab") {
        applyTabChange(nav.tab, nav.traceRunId);
      } else {
        applyWorkspaceChange(nav.wsId);
      }
    },
    [applyTabChange, applyWorkspaceChange]
  );

  const handleStayOnPanel = () => {
    if (isSaving) return;
    setPendingNav(null);
  };

  const handleDiscardAndSwitch = () => {
    if (isSaving) return;
    resetAll();
    const target = pendingNav;
    setPendingNav(null);
    if (target) {
      executePendingNav(target);
    }
  };

  const handleSaveAndSwitch = async () => {
    const ok = await saveAll();
    const target = pendingNav;
    setPendingNav(null);
    if (ok && target) {
      executePendingNav(target);
    }
  };

  const handleAuthSuccess = (user: User, wsList: WorkspaceInfo[]) => {
    setCurrentUser(user);
    setWorkspaces(wsList);
    if (wsList.length > 0) {
      const preferredWsId = authService.getActiveWorkspaceId() || activeWorkspaceId;
      const stillValid = wsList.some((w) => w.workspace_id === preferredWsId);
      const target = stillValid ? preferredWsId : wsList[0].workspace_id;
      setActiveWorkspaceId(target);
      authService.setActiveWorkspaceId(target);
    } else {
      setActiveWorkspaceId("");
    }
    if (user.role === "staff") {
      router.replace("/staff/inbox");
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
    setActiveOpBanner(null);
    clearAlertToasts();
    setEditingDoc(null);
    setDetailDocId(null);
    cancelScheduledFetch();
    fetchAbortControllerRef.current?.abort();
    fetchAbortControllerRef.current = null;
    sessionActiveOpsRef.current.clear();
    notifiedTerminalOpsRef.current.clear();
    latestEventsByOpIdRef.current.clear();
    latestEventsByDocIdRef.current.clear();
    openAuthModal("login");
  };

  const handleUploadSuccess = (handle: OperationHandle) => {
    trackNewOperation(
      handle,
      `Tác vụ ${handle.op_id.slice(0, 8)} cho '${handle.doc_id}' đã được tiếp nhận, đang kiểm tra & index...`
    );
  };

  const handleEditSuccess = (handle: OperationHandle) => {
    trackNewOperation(
      handle,
      `Đã lưu chỉnh sửa cho '${handle.doc_id}' (Tác vụ: ${handle.op_id.slice(0, 8)}). Đang cập nhật & index lại...`
    );
  };

  const openEditModal = (
    docId: string,
    versions?: { activeVersion: number; latestVersion: number }
  ) => {
    const existing = documents.find((d) => d.doc_id === docId);
    setEditingDoc({
      docId,
      activeVersion: versions?.activeVersion ?? existing?.active_version ?? 1,
      latestVersion: versions?.latestVersion ?? existing?.latest_version ?? 1,
    });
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

  const handleRollback = (docId: string, version: number) => {
    setPendingConfirm({ type: "rollback", docId, version });
  };

  const executeRollback = async (docId: string, version: number) => {
    setError(null);
    try {
      const handle = await portalKbService.rollbackDocument(
        activeWorkspaceId,
        docId,
        version
      );
      trackNewOperation(
        handle,
        `Đã gửi yêu cầu khôi phục '${docId}' về v${version} (Tác vụ: ${handle.op_id.slice(0, 8)}).`
      );
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Khôi phục phiên bản thất bại");
    }
  };

  const handleRetract = (docId: string) => {
    setPendingConfirm({ type: "retract", docId });
  };

  const executeRetract = async (docId: string) => {
    setError(null);
    try {
      const handle = await portalKbService.retractDocument(activeWorkspaceId, docId);
      trackNewOperation(
        handle,
        `Đã gửi yêu cầu thu hồi '${docId}' (Tác vụ: ${handle.op_id.slice(0, 8)}).`
      );
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Thu hồi tài liệu thất bại");
    }
  };

  const waitForOperation = async (opId: string, timeoutMs = 180000) => {
    const existing = latestEventsByOpIdRef.current.get(opId);
    if (existing && isTerminalOperationStatus(existing.status)) {
      return existing;
    }
    return portalKbService.waitForOperation(activeWorkspaceId, opId, {
      timeoutMs,
      onEvent: (ev) => handleOperationEventRef.current(ev),
    });
  };

  const handleDeleteDoc = (docId: string, state?: string) => {
    if (deletingDocIds[docId]) return;
    setPendingConfirm({ type: "delete", docId, state });
  };

  const executeDeleteDoc = async (docId: string, state?: string) => {
    if (deletingDocIds[docId]) return;
    const upperState = (state || "").trim().toUpperCase();
    const needsRetract = upperState === "ACTIVE" || upperState === "STORED";
    setError(null);
    setDeletingDocIds((prev) => ({ ...prev, [docId]: true }));
    try {
      if (needsRetract) {
        const retractHandle = await portalKbService.retractDocument(
          activeWorkspaceId,
          docId
        );
        trackNewOperation(
          retractHandle,
          `Đang thu hồi '${docId}' trước khi xóa (Tác vụ: ${retractHandle.op_id.slice(0, 8)})...`
        );
        const retractEvent = await waitForOperation(retractHandle.op_id);
        if (String(retractEvent.status).toUpperCase() !== "SUCCEEDED") {
          throw new Error(
            retractEvent.error?.message ||
              `Thu hồi '${docId}' thất bại (${retractEvent.status}).`
          );
        }
      }

      const handle = await portalKbService.deleteDocument(activeWorkspaceId, docId);
      trackNewOperation(
        handle,
        `Đã gửi yêu cầu xóa '${docId}' (Tác vụ: ${handle.op_id.slice(0, 8)}).`
      );
      if (detailDocId === docId) setDetailDocId(null);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Xóa tài liệu thất bại");
    } finally {
      setDeletingDocIds((prev) => {
        if (!prev[docId]) return prev;
        const next = { ...prev };
        delete next[docId];
        return next;
      });
    }
  };

  const handleCancelOperation = (opId: string) => {
    setPendingConfirm({ type: "cancelOp", opId });
  };

  const executeCancelOperation = async (opId: string) => {
    setError(null);
    try {
      const result = await portalKbService.cancelOperation(activeWorkspaceId, opId);
      pushPortalAlert(
        result.cancelled ? "warning" : "info",
        result.cancelled
          ? `Đã gửi yêu cầu hủy tác vụ ${opId.slice(0, 8)}.`
          : `Tác vụ ${opId.slice(0, 8)} không thể hủy (đã kết thúc hoặc không tìm thấy).`
      );
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Hủy tác vụ thất bại");
    }
  };

  const handleConfirmPendingAction = () => {
    if (!pendingConfirm) return;
    const action = pendingConfirm;
    setPendingConfirm(null);
    if (action.type === "rollback") {
      void executeRollback(action.docId, action.version);
    } else if (action.type === "retract") {
      void executeRetract(action.docId);
    } else if (action.type === "delete") {
      void executeDeleteDoc(action.docId, action.state);
    } else if (action.type === "cancelOp") {
      void executeCancelOperation(action.opId);
    }
  };

  const handleDirectoryFileUploaded = (
    handle: OperationHandle,
    relativePath: string
  ) => {
    trackNewOperation(
      handle,
      `Đã gửi '${relativePath}' (Tác vụ: ${handle.op_id.slice(0, 8)}). Đang kiểm tra và index...`
    );
  };

  const handleReconcile = async () => {
    setReconciling(true);
    setError(null);
    try {
      const result = await portalKbService.reconcile(
        activeWorkspaceId,
        currentUser?.username
      );
      const stats = result.stats || {};
      const parts = [
        `${stats.documents_checked ?? 0} tài liệu đã kiểm tra`,
        `${stats.resumed_stored ?? 0} tiếp tục xử lý`,
        `${stats.repaired_active ?? 0} đồng bộ lại nội dung`,
        `${stats.purged_retracted ?? 0} dọn dữ liệu đã thu hồi`,
      ];
      if (stats.skipped_in_flight) {
        parts.push(`${stats.skipped_in_flight} bỏ qua do đang xử lý`);
      }
      const wsDisplayName =
        workspaces.find((ws) => ws.workspace_id === activeWorkspaceId)?.name ||
        workspaceLabel(activeWorkspaceId);
      pushPortalAlert(
        "success",
        `Đã đồng bộ lại kho tri thức "${wsDisplayName}": ${parts.join(", ")}.`
      );
      fetchDocuments();
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Đồng bộ lại kho tri thức thất bại"
      );
    } finally {
      setReconciling(false);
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

  const toasts: ToastItem[] = activeOpBanner
    ? [
        ...alertToasts,
        {
          id: ACTIVE_OP_TOAST_ID,
          tone: activeOpBanner.tone,
          message: activeOpBanner.message,
          persistent: true,
        },
      ]
    : alertToasts;

  if (!isAuthReady) {
    return (
      <AuroraBackground className="grid place-items-center">
        <main id="main-content" tabIndex={-1} className="focus:outline-none">
          <h1 className="sr-only">Cổng doanh nghiệp BizCare</h1>
          <div
            role="status"
            className="flex items-center gap-2.5 text-[13px] text-ink-soft"
          >
            <Spinner size="sm" decorative />
            Đang kiểm tra phiên đăng nhập…
          </div>
        </main>
      </AuroraBackground>
    );
  }

  const activeTabBlock = PORTAL_TABS.find((t) => t.id === activeTab)?.block;

  return (
    <AuroraBackground>
      <div className="flex min-h-screen flex-col">
        <SkipLink />
        <ToastStack toasts={toasts} onDismiss={handleDismissToast} />
        {/* Top bar: a quiet botanical-pine mark, like the Staff Inbox header. */}
        <header className="sticky top-0 z-40 border-b border-edgeHair bg-surface">
          <div className="mx-auto flex h-14 max-w-7xl items-center justify-between gap-3 px-4 sm:px-6">
            <div className="flex min-w-0 items-center gap-3">
              <Link
                href="/portal"
                className="flex shrink-0 items-center gap-2.5 text-[15px] font-semibold tracking-tight text-ink bizcare-focus focus-visible:rounded"
              >
                <BizCareIcon className="h-6 w-6 shrink-0" />
                <span className="truncate">BizCare</span>
              </Link>
              <span className="hidden h-4 w-px bg-edgeHair sm:block" aria-hidden="true" />
              {currentUser?.role === "owner" ? (
                <ConsoleSwitcher activeConsole="portal" userRole={currentUser.role} />
              ) : (
                <span className="hidden min-w-0 truncate text-[13px] text-ink-mute sm:inline">
                  Cổng doanh nghiệp · {PORTAL_TABS.find((t) => t.id === activeTab)?.block}
                </span>
              )}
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
                      className="h-8 max-w-[13rem] cursor-pointer appearance-none rounded-lg border border-edgeControl bg-surface-subtle/60 py-1 pl-2.5 pr-8 text-[13px] font-medium text-ink hover:border-edgeStrong hover:bg-surface-subtle focus-visible:border-accent bizcare-focus"
                    >
                      {workspaces.map((ws) => (
                        <option key={ws.workspace_id} value={ws.workspace_id}>
                          {ws.name}
                        </option>
                      ))}
                    </select>
                    <ChevronDown className="pointer-events-none absolute right-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-mute" aria-hidden="true" />
                  </label>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => openAuthModal("create_ws")}
                    className="whitespace-nowrap"
                  >
                    + Tạo doanh nghiệp mới
                  </Button>
                </div>
              )}

              {/* Auth info & Login button */}
              {currentUser ? (
                <AccountPopover
                  user={currentUser}
                  onLogout={handleLogout}
                  onNotify={pushPortalAlert}
                />
              ) : (
                <Button size="sm" onClick={() => openAuthModal("login")}>
                  Đăng nhập
                </Button>
              )}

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
                idPrefix={tabsIdPrefix}
              />
            </div>
          </nav>
        )}

        {/* Main Content */}
        <main
          id="main-content"
          tabIndex={-1}
          className="mx-auto w-full max-w-7xl flex-1 px-4 pb-12 pt-6 focus:outline-none sm:px-6"
        >
          <h1 className="sr-only">
            {currentUser && !isForbiddenRole && activeWorkspaceId && activeTabBlock
              ? `Cổng doanh nghiệp BizCare — ${activeTabBlock}`
              : "Cổng doanh nghiệp BizCare"}
          </h1>
          {!currentUser ? (
            <EmptyState
              title="Đăng nhập để vào cổng doanh nghiệp"
              hint="Đăng nhập hoặc đăng ký tài khoản chủ doanh nghiệp để quản lý không gian làm việc và khối tri thức."
              className="mx-auto max-w-lg py-16"
              action={<Button onClick={() => openAuthModal("login")}>Đăng nhập / Đăng ký doanh nghiệp</Button>}
            />
          ) : isForbiddenRole ? (
            <EmptyState
              title="Bạn không có quyền truy cập trang này"
              hint={`Cổng doanh nghiệp dành cho chủ doanh nghiệp để quản lý tài liệu và chính sách. Tài khoản của bạn mang vai trò '${currentUser.role}' nên không thể xem hoặc sửa kho tri thức.`}
              className="mx-auto max-w-lg py-16"
              action={
                <div className="flex flex-wrap justify-center gap-3">
                  <Button onClick={() => openAuthModal("login")}>
                    Đăng nhập bằng tài khoản chủ doanh nghiệp
                  </Button>
                  {currentUser.role === "staff" && (
                    <Link
                      href="/staff/inbox"
                      className={buttonClasses({ variant: "outline" })}
                    >
                      Chuyển sang Hộp thư nhân viên
                    </Link>
                  )}
                </div>
              }
            />
          ) : !activeWorkspaceId ? (
            <EmptyState
              title="Chưa có không gian làm việc nào"
              hint="Tạo không gian đầu tiên cho doanh nghiệp của bạn để bắt đầu tải tài liệu tri thức."
              className="mx-auto max-w-lg py-16"
              action={<Button onClick={() => openAuthModal("create_ws")}>+ Tạo không gian mới</Button>}
            />
          ) : (
            <div
              role="tabpanel"
              id={getSlidingTabPanelId(tabsIdPrefix, activeTab)}
              aria-labelledby={getSlidingTabId(tabsIdPrefix, activeTab)}
              tabIndex={0}
              className="focus-visible:outline-none"
            >
              {activeTab === "assistant" && <AssistantConfigPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
              {activeTab === "business" && <BusinessConfigPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
              {activeTab === "staff" && <StaffManagementPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
              {activeTab === "widget" && <WidgetEmbedPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
              {activeTab === "fanpage" && (
                <FanpagePanel
                  key={activeWorkspaceId}
                  workspaceId={activeWorkspaceId}
                  onOpenTraceRun={handleOpenTraceRun}
                />
              )}
              {activeTab === "dashboard" && <DashboardPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
              {activeTab === "traces" && (
                <TraceExplorerPanel
                  key={activeWorkspaceId}
                  workspaceId={activeWorkspaceId}
                  initialRunId={selectedTraceRunId}
                />
              )}

              {activeTab === "kb" && (
                <div className="space-y-4">
                  {/* Document list */}
                  <DocumentListView
                    documents={documents}
                    latestOpsByDocId={latestOpsByDocId}
                    lastErrorsByDocId={lastErrorsByDocId}
                    deletingDocIds={deletingDocIds}
                    loading={loading}
                    error={error}
                    onRefresh={fetchDocuments}
                    onOpenUpload={openNewUploadModal}
                    onOpenDirectoryIngest={() => setDirectoryIngestOpen(true)}
                    onReconcile={handleReconcile}
                    reconciling={reconciling}
                    onSelectDoc={(docId) => setDetailDocId(docId)}
                    onEditDoc={openEditModal}
                    onUploadNewVersion={openReplaceUploadModal}
                    onReindexDoc={handleReindex}
                    onRetractDoc={handleRetract}
                    onDeleteDoc={handleDeleteDoc}
                    onCancelOperation={handleCancelOperation}
                    onVisibleErroredDocIdsChange={handleVisibleErroredDocIdsChange}
                  />
                  <KnowledgeQueryPanel
                    key={`query-${activeWorkspaceId}`}
                    workspaceId={activeWorkspaceId}
                  />
                </div>
              )}
            </div>
          )}
        </main>

        {currentUser && !isForbiddenRole && activeWorkspaceId && <StickySaveBar />}
      </div>

      {/* Unsaved changes confirmation dialog */}
      <UnsavedChangesDialog
        isOpen={pendingNav !== null}
        canSave={canSave}
        isSaving={isSaving}
        onStay={handleStayOnPanel}
        onDiscard={handleDiscardAndSwitch}
        onSaveAndSwitch={() => void handleSaveAndSwitch()}
      />

      {/* S1 Auth Modal */}
      <AuthModal
        isOpen={authModalOpen}
        onClose={() => setAuthModalOpen(false)}
        initialTab={authModalInitialTab}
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

      {/* Directory ingest modal */}
      <DirectoryIngestModal
        isOpen={directoryIngestOpen}
        onClose={() => setDirectoryIngestOpen(false)}
        workspaceId={activeWorkspaceId}
        ownerUsername={currentUser?.username || "owner"}
        onFileUploaded={handleDirectoryFileUploaded}
      />

      {/* Document Detail Drawer */}
      <DocumentDetailDrawer
        isOpen={Boolean(detailDocId)}
        onClose={() => setDetailDocId(null)}
        workspaceId={activeWorkspaceId}
        docId={detailDocId}
        latestOp={detailDocId ? latestOpsByDocId[detailDocId] ?? null : null}
        onEditClick={(docId, versions) => openEditModal(docId, versions)}
        onUploadNewVersionClick={(docId) => {
          setDetailDocId(null);
          openReplaceUploadModal(docId);
        }}
        onReindexClick={handleReindex}
        onRollbackClick={handleRollback}
        onMetadataUpdated={fetchDocuments}
      />

      {/* Inline Document Editor Modal */}
      <DocumentEditorModal
        isOpen={Boolean(editingDoc)}
        onClose={() => setEditingDoc(null)}
        workspaceId={activeWorkspaceId}
        docId={editingDoc?.docId ?? null}
        activeVersion={editingDoc?.activeVersion ?? 1}
        latestVersion={editingDoc?.latestVersion ?? 1}
        ownerUsername={currentUser?.username || "owner"}
        onSaveSuccess={handleEditSuccess}
      />

      {/* Shared confirmation dialog for KB destructive actions */}
      <ConfirmDialog
        isOpen={pendingConfirm !== null}
        title={
          pendingConfirm?.type === "rollback"
            ? "Khôi phục phiên bản tài liệu?"
            : pendingConfirm?.type === "retract"
            ? "Thu hồi tài liệu khỏi tìm kiếm?"
            : pendingConfirm?.type === "delete"
            ? "Xóa vĩnh viễn tài liệu?"
            : "Hủy tác vụ đang chạy?"
        }
        description={
          pendingConfirm?.type === "rollback" ? (
            <>
              Khôi phục tài liệu{" "}
              <strong className="font-mono text-ink">{pendingConfirm.docId}</strong> về
              phiên bản <strong>v{pendingConfirm.version}</strong>.
            </>
          ) : pendingConfirm?.type === "retract" ? (
            <>
              Thu hồi tài liệu{" "}
              <strong className="font-mono text-ink">{pendingConfirm.docId}</strong> khỏi kết
              quả tìm kiếm của trợ lý AI. Tài liệu vẫn còn trong kho và có thể index lại sau.
            </>
          ) : pendingConfirm?.type === "delete" ? (
            <>
              Xóa vĩnh viễn tài liệu{" "}
              <strong className="font-mono text-ink">{pendingConfirm.docId}</strong> khỏi kho
              tri thức.
            </>
          ) : pendingConfirm?.type === "cancelOp" ? (
            <>
              Gửi yêu cầu hủy tác vụ{" "}
              <strong className="font-mono text-ink">
                {pendingConfirm.opId.slice(0, 8)}
              </strong>
              .
            </>
          ) : (
            ""
          )
        }
        impact={
          pendingConfirm?.type === "delete" ? (
            (() => {
              const upperState = (pendingConfirm.state || "").trim().toUpperCase();
              const needsRetract = upperState === "ACTIVE" || upperState === "STORED";
              return needsRetract
                ? `Tài liệu đang ở trạng thái ${upperState}. Hệ thống sẽ thu hồi khỏi tìm kiếm trước rồi xóa toàn bộ phiên bản và vector tìm kiếm. Hành động này không thể hoàn tác.`
                : "Tất cả phiên bản và vector tìm kiếm của tài liệu sẽ bị xóa vĩnh viễn. Hành động này không thể hoàn tác.";
            })()
          ) : undefined
        }
        confirmLabel={
          pendingConfirm?.type === "rollback"
            ? "Khôi phục phiên bản"
            : pendingConfirm?.type === "retract"
            ? "Thu hồi tài liệu"
            : pendingConfirm?.type === "delete"
            ? "Xóa vĩnh viễn"
            : "Hủy tác vụ"
        }
        onConfirm={handleConfirmPendingAction}
        onCancel={() => setPendingConfirm(null)}
      />
    </AuroraBackground>
  );
}
