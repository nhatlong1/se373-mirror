"use client";

import React, { useState, useEffect, useCallback } from "react";
import Link from "next/link";
import { User, WorkspaceInfo } from "@/types/auth";
import { IndexDocumentEntry, OperationHandle } from "@/types/portal";
import { authService } from "@/services/authService";
import { portalKbService } from "@/services/portalKbService";
import { AuthModal } from "@/components/portal/AuthModal";
import {
  DocumentListView,
  resolvePortalIndexStatus,
} from "@/components/portal/DocumentListView";
import { DocumentUploadModal } from "@/components/portal/DocumentUploadModal";
import { DocumentDetailDrawer } from "@/components/portal/DocumentDetailDrawer";
import { DocumentEditorModal } from "@/components/portal/DocumentEditorModal";
import { Button } from "@/components/ui/Button";

export default function PortalPage() {
  const [currentUser, setCurrentUser] = useState<User | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceInfo[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string>("");
  const [authModalOpen, setAuthModalOpen] = useState(false);

  // Documents state
  const [documents, setDocuments] = useState<IndexDocumentEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Active modals / drawers
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [detailDocId, setDetailDocId] = useState<string | null>(null);
  const [editorDocId, setEditorDocId] = useState<string | null>(null);
  const [editorDocVersion, setEditorDocVersion] = useState<number>(1);

  // Operation notifications & live status tracking
  const [activeOpMessage, setActiveOpMessage] = useState<string | null>(null);
  const [trackedOpId, setTrackedOpId] = useState<string | null>(null);

  // Initialize Auth from persisted session only (never auto-login hardcoded passwords)
  useEffect(() => {
    const user = authService.getCurrentUser();
    const token = authService.getToken();
    const storedWs = authService.getActiveWorkspaceId();

    if (user && token) {
      setCurrentUser(user);
      setActiveWorkspaceId(storedWs);
      authService
        .getWorkspaces()
        .then((wsList) => {
          setWorkspaces(wsList);
          if (
            wsList.length > 0 &&
            !wsList.some((w) => w.workspace_id === storedWs)
          ) {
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

  // Fetch documents for active workspace when authenticated as owner
  const fetchDocuments = useCallback(async () => {
    if (!currentUser || currentUser.role !== "owner" || !activeWorkspaceId) {
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const idx = await portalKbService.listDocuments(activeWorkspaceId);
      setDocuments(idx.documents);
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Không thể tải danh sách tài liệu"
      );
    } finally {
      setLoading(false);
    }
  }, [currentUser, activeWorkspaceId]);

  useEffect(() => {
    fetchDocuments();
  }, [fetchDocuments]);

  // Periodic polling for in-flight operations & indexing status (S4)
  useEffect(() => {
    if (!currentUser || currentUser.role !== "owner" || !activeWorkspaceId) {
      return;
    }
    const hasActiveIndexing =
      Boolean(trackedOpId) ||
      documents.some((d) => {
        const s = resolvePortalIndexStatus(d);
        return s === "indexing" || s === "pending";
      });
    if (!hasActiveIndexing) return;

    const interval = setInterval(async () => {
      if (trackedOpId) {
        try {
          const ev = await portalKbService.getOperation(
            activeWorkspaceId,
            trackedOpId
          );
          if (ev.status === "SUCCEEDED") {
            setActiveOpMessage(
              `Hoàn tất tác vụ ${ev.op_id.slice(0, 8)}: tài liệu đã index (${ev.stage}).`
            );
            setTrackedOpId(null);
          } else if (ev.status === "FAILED") {
            setActiveOpMessage(
              `Tác vụ ${ev.op_id.slice(0, 8)} thất bại: ${ev.error?.message || ev.stage}`
            );
            setTrackedOpId(null);
          }
        } catch {
          setTrackedOpId(null);
        }
      }
      fetchDocuments();
    }, 2500);

    return () => clearInterval(interval);
  }, [currentUser, activeWorkspaceId, documents, trackedOpId, fetchDocuments]);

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
    setTrackedOpId(null);
    setAuthModalOpen(true);
  };

  const handleUploadSuccess = (handle: OperationHandle) => {
    setTrackedOpId(handle.op_id);
    setActiveOpMessage(
      `Tác vụ ${handle.op_id.slice(0, 8)} đã được lập lịch index.`
    );
    fetchDocuments();
  };

  const handleSaveEditSuccess = (handle: OperationHandle) => {
    setTrackedOpId(handle.op_id);
    setActiveOpMessage(
      `Đã lưu phiên bản mới và lập lịch index (Tác vụ ${handle.op_id.slice(0, 8)}).`
    );
    fetchDocuments();
  };

  const handleReindex = async (docId: string) => {
    try {
      const handle = await portalKbService.reindexDocument(
        activeWorkspaceId,
        docId,
        currentUser?.username || "owner"
      );
      setTrackedOpId(handle.op_id);
      setActiveOpMessage(
        `Đã gửi yêu cầu reindex cho ${docId} (Tác vụ: ${handle.op_id.slice(0, 8)}).`
      );
      fetchDocuments();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Reindex thất bại");
    }
  };

  const isForbiddenRole = currentUser && currentUser.role !== "owner";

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
              Khối Tri thức Doanh nghiệp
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
            {/* Active Operation Banner (S4 status) */}
            {activeOpMessage && (
              <div className="mb-4 p-3 bg-blue-50 dark:bg-blue-950/40 border border-blue-200 dark:border-blue-900/60 rounded-xl text-xs text-blue-700 dark:text-blue-300 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <span>ℹ️</span>
                  <span>{activeOpMessage}</span>
                </div>
                <button
                  onClick={() => setActiveOpMessage(null)}
                  className="text-blue-500 font-bold"
                >
                  ✕
                </button>
              </div>
            )}

            {/* S2 & S4 Document List View */}
            <DocumentListView
              documents={documents}
              loading={loading}
              error={error}
              onRefresh={fetchDocuments}
              onOpenUpload={() => setUploadModalOpen(true)}
              onSelectDoc={(docId) => setDetailDocId(docId)}
              onEditDoc={(docId, version) => {
                setEditorDocId(docId);
                setEditorDocVersion(version);
              }}
              onReindexDoc={handleReindex}
            />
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
        actor={currentUser?.username || "owner"}
        onUploadSuccess={handleUploadSuccess}
      />

      {/* S2 & S4 Document Detail Drawer */}
      <DocumentDetailDrawer
        isOpen={Boolean(detailDocId)}
        onClose={() => setDetailDocId(null)}
        workspaceId={activeWorkspaceId}
        docId={detailDocId}
        onEditClick={(docId, version) => {
          setDetailDocId(null);
          setEditorDocId(docId);
          setEditorDocVersion(version);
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
        actor={currentUser?.username || "owner"}
        onSaveSuccess={handleSaveEditSuccess}
      />
    </div>
  );
}
