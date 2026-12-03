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
import { DocumentEditorModal } from "@/components/portal/DocumentEditorModal";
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

/** Portal sections: knowledge block (P3-T10, S2–S5) + configuration & connection block (P3-T11, S6–S11). */
const PORTAL_TABS = [
  { id: "kb", label: "📚 Tri thức", block: "Khối Tri thức Doanh nghiệp" },
  { id: "assistant", label: "🤖 Trợ lý", block: "Cấu hình trợ lý" },
  { id: "business", label: "🏪 Doanh nghiệp", block: "Cấu hình doanh nghiệp" },
  { id: "widget", label: "🧩 Mã nhúng", block: "Mã nhúng widget" },
  { id: "fanpage", label: "💬 Fanpage", block: "Kết nối fanpage" },
  { id: "dashboard", label: "📊 Thống kê", block: "Dashboard & eval" },
  { id: "traces", label: "🔍 Trace", block: "Trace explorer" },
] as const;
type PortalTab = (typeof PORTAL_TABS)[number]["id"];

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
  const [detailDocId, setDetailDocId] = useState<string | null>(null);
  const [editorDocId, setEditorDocId] = useState<string | null>(null);
  const [editorDocVersion, setEditorDocVersion] = useState<number>(1);
  const [editorDocLatestVersion, setEditorDocLatestVersion] =
    useState<number>(1);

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
          authService.logout();
          setCurrentUser(null);
          setWorkspaces([]);
          setActiveWorkspaceId("");
          setAuthModalOpen(true);
        });
    } else {
      setAuthModalOpen(true);
    }
  }, []);

  // Fetch documents & hydrate persisted last_error for STORED documents (S2 & S4)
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

  // Real-time SSE subscription to workspace operation events (S4)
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

  const handleLogout = () => {
    authService.logout();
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

  const handleSaveEditSuccess = (handle: OperationHandle) => {
    trackNewOperation(
      handle,
      `Đã gửi bản chỉnh sửa '${handle.doc_id}' (Tác vụ ${handle.op_id.slice(0, 8)}), đang index lại...`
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

  const isForbiddenRole = currentUser && currentUser.role !== "owner";

  const bannerClasses =
    opBanner?.tone === "success"
      ? "bg-emerald-50 dark:bg-emerald-950/40 border-emerald-200 dark:border-emerald-900/60 text-emerald-700 dark:text-emerald-300"
      : opBanner?.tone === "warning"
      ? "bg-amber-50 dark:bg-amber-950/40 border-amber-200 dark:border-amber-900/60 text-amber-800 dark:text-amber-300"
      : opBanner?.tone === "error"
      ? "bg-red-50 dark:bg-red-950/40 border-red-200 dark:border-red-900/60 text-red-700 dark:text-red-300"
      : "bg-blue-50 dark:bg-blue-950/40 border-blue-200 dark:border-blue-900/60 text-blue-700 dark:text-blue-300";

  const bannerIcon =
    opBanner?.tone === "success"
      ? "✅"
      : opBanner?.tone === "warning"
      ? "⚠️"
      : opBanner?.tone === "error"
      ? "❌"
      : "ℹ️";

  return (
    <div className="min-h-screen bg-zinc-50 dark:bg-zinc-950 text-zinc-900 dark:text-zinc-100 flex flex-col font-sans">
      {/* Navigation & Header (S1) */}
      <header className="border-b border-zinc-200 dark:border-zinc-800 bg-white/80 dark:bg-zinc-900/80 backdrop-blur-md sticky top-0 z-40">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <Link href="/" className="font-bold text-base flex items-center gap-2">
              <span className="p-1.5 rounded-xl bg-blue-600 text-white text-sm">
                🏢
              </span>
              <span>BizCare Portal</span>
            </Link>
            <span className="text-zinc-300 dark:text-zinc-700">|</span>
            <span className="text-xs font-semibold text-zinc-600 dark:text-zinc-400">
              {PORTAL_TABS.find((t) => t.id === activeTab)?.block}
            </span>
          </div>

          <div className="flex items-center gap-3">
            {/* Workspace selector dropdown */}
            {currentUser && currentUser.role === "owner" && (
              <div className="flex items-center gap-2">
                <span className="text-xs text-zinc-400 hidden sm:inline">
                  Workspace:
                </span>
                <select
                  value={activeWorkspaceId}
                  onChange={(e) => handleWorkspaceChange(e.target.value)}
                  className="px-3 py-1.5 text-xs font-semibold rounded-xl border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 text-zinc-800 dark:text-zinc-200 focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  {workspaces.map((ws) => (
                    <option key={ws.workspace_id} value={ws.workspace_id}>
                      {ws.name} ({ws.workspace_id})
                    </option>
                  ))}
                </select>
              </div>
            )}

            {/* Auth info & Login button */}
            {currentUser ? (
              <div className="flex items-center gap-2">
                <button
                  onClick={() => setAuthModalOpen(true)}
                  className="flex items-center gap-2 px-3 py-1.5 rounded-xl text-xs font-medium bg-zinc-100 dark:bg-zinc-800 hover:bg-zinc-200 dark:hover:bg-zinc-750 transition-colors"
                >
                  <span>{currentUser.full_name || currentUser.username}</span>
                  <span
                    className={`px-1.5 py-0.5 rounded text-[10px] font-bold uppercase ${
                      currentUser.role === "owner"
                        ? "bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300"
                        : "bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300"
                    }`}
                  >
                    {currentUser.role}
                  </span>
                </button>
              </div>
            ) : (
              <Button size="sm" onClick={() => setAuthModalOpen(true)}>
                Đăng nhập
              </Button>
            )}

            <Link
              href="/"
              className="text-xs font-medium text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200"
            >
              Về Trang chủ
            </Link>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 max-w-7xl mx-auto w-full px-4 sm:px-6 py-6">
        {!currentUser ? (
          <div className="py-16 text-center max-w-lg mx-auto">
            <div className="text-5xl mb-4">🔐</div>
            <h2 className="text-xl font-bold mb-2">
              Yêu cầu đăng nhập Portal Khối Tri thức
            </h2>
            <p className="text-sm text-zinc-500 mb-6">
              Vui lòng đăng nhập hoặc đăng ký tài khoản Chủ doanh nghiệp (Owner)
              để quản lý Workspace và Khối Tri thức.
            </p>
            <Button onClick={() => setAuthModalOpen(true)}>
              Đăng nhập / Đăng ký Doanh nghiệp
            </Button>
          </div>
        ) : isForbiddenRole ? (
          <div className="py-16 text-center max-w-lg mx-auto">
            <div className="text-6xl mb-4">🚫</div>
            <h2 className="text-2xl font-bold text-red-600 dark:text-red-400 mb-2">
              403 - Quyền truy cập bị từ chối
            </h2>
            <p className="text-sm text-zinc-600 dark:text-zinc-400 mb-6 leading-relaxed">
              Trang <strong>Portal Khối Tri thức</strong> được thiết kế dành
              riêng cho <strong>Chủ doanh nghiệp (Owner)</strong> để quản lý
              tài liệu và chính sách. Tài khoản của bạn mang vai trò{" "}
              <strong>&apos;{currentUser.role}&apos;</strong>, do đó không có
              quyền truy cập hoặc sửa đổi kho tri thức theo quy định RBAC
              BizCare §1.4 &amp; §6.
            </p>
            <div className="flex justify-center gap-3">
              <Button onClick={() => setAuthModalOpen(true)}>
                Đăng nhập bằng tài khoản Chủ doanh nghiệp
              </Button>
              <Link href="/staff/inbox">
                <Button variant="outline">Chuyển sang Hộp thư Nhân viên</Button>
              </Link>
            </div>
          </div>
        ) : !activeWorkspaceId ? (
          <div className="py-16 text-center max-w-lg mx-auto">
            <div className="text-5xl mb-4">🏢</div>
            <h2 className="text-xl font-bold mb-2">
              Chưa có Workspace nào được chọn
            </h2>
            <p className="text-sm text-zinc-500 mb-6">
              Tạo Workspace đầu tiên cho doanh nghiệp của bạn để bắt đầu tải
              tài liệu tri thức.
            </p>
            <Button onClick={() => setAuthModalOpen(true)}>
              + Tạo Workspace mới
            </Button>
          </div>
        ) : (
          <>
            {/* Section tabs: S2–S5 knowledge (P3-T10), S6–S11 configuration & connection (P3-T11) */}
            <nav
              className="mb-5 flex gap-1 overflow-x-auto border-b border-zinc-200 dark:border-zinc-800"
              aria-label="Các khối của Portal"
            >
              {PORTAL_TABS.map((tab) => (
                <button
                  key={tab.id}
                  onClick={() => handleTabChange(tab.id)}
                  aria-current={activeTab === tab.id ? "page" : undefined}
                  className={`px-3 py-2 text-xs font-semibold whitespace-nowrap border-b-2 -mb-px transition-colors ${
                    activeTab === tab.id
                      ? "border-blue-600 text-blue-700 dark:text-blue-300"
                      : "border-transparent text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </nav>

            {activeTab === "assistant" && <AssistantConfigPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
            {activeTab === "business" && <BusinessConfigPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
            {activeTab === "widget" && <WidgetEmbedPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
            {activeTab === "fanpage" && <FanpagePanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
            {activeTab === "dashboard" && <DashboardPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}
            {activeTab === "traces" && <TraceExplorerPanel key={activeWorkspaceId} workspaceId={activeWorkspaceId} />}

            {activeTab === "kb" && (
            <>
            {/* Active Operation Banner (S3/S4/S5 status) */}
            {opBanner && (
              <div
                className={`mb-4 p-3 border rounded-xl text-xs flex items-center justify-between ${bannerClasses}`}
              >
                <div className="flex items-center gap-2">
                  <span>{bannerIcon}</span>
                  <span>{opBanner.message}</span>
                </div>
                <button
                  onClick={() => setOpBanner(null)}
                  className="font-bold ml-4 opacity-80 hover:opacity-100"
                >
                  ✕
                </button>
              </div>
            )}

            {/* S2 & S4 Document List View */}
            <DocumentListView
              documents={documents}
              latestOpsByDocId={latestOpsByDocId}
              lastErrorsByDocId={lastErrorsByDocId}
              loading={loading}
              error={error}
              onRefresh={fetchDocuments}
              onOpenUpload={() => setUploadModalOpen(true)}
              onSelectDoc={(docId) => setDetailDocId(docId)}
              onEditDoc={(docId, version, latestVersion) => {
                setEditorDocId(docId);
                setEditorDocVersion(version);
                setEditorDocLatestVersion(latestVersion);
              }}
              onReindexDoc={handleReindex}
            />
            </>
            )}
          </>
        )}
      </main>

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

      {/* S3 Upload Modal */}
      <DocumentUploadModal
        isOpen={uploadModalOpen}
        onClose={() => setUploadModalOpen(false)}
        workspaceId={activeWorkspaceId}
        ownerUsername={currentUser?.username || "owner"}
        onUploadSuccess={handleUploadSuccess}
      />

      {/* S2 & S4 Document Detail Drawer */}
      <DocumentDetailDrawer
        isOpen={Boolean(detailDocId)}
        onClose={() => setDetailDocId(null)}
        workspaceId={activeWorkspaceId}
        docId={detailDocId}
        latestOp={detailDocId ? latestOpsByDocId[detailDocId] ?? null : null}
        onEditClick={(docId, version, latestVersion) => {
          setDetailDocId(null);
          setEditorDocId(docId);
          setEditorDocVersion(version);
          setEditorDocLatestVersion(latestVersion);
        }}
        onReindexClick={handleReindex}
      />

      {/* S5 FAQ / Policy Editor Modal */}
      <DocumentEditorModal
        isOpen={Boolean(editorDocId)}
        onClose={() => setEditorDocId(null)}
        workspaceId={activeWorkspaceId}
        docId={editorDocId}
        activeVersion={editorDocVersion}
        latestVersion={editorDocLatestVersion}
        ownerUsername={currentUser?.username || "owner"}
        onSaveSuccess={handleSaveEditSuccess}
      />
    </div>
  );
}
