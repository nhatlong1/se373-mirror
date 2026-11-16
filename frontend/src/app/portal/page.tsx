"use client";

import React, { useState, useEffect, useCallback } from "react";
import Link from "next/link";
import { User, WorkspaceInfo } from "@/types/auth";
import { IndexDocumentEntry, OperationHandle } from "@/types/portal";
import { authService } from "@/services/authService";
import { portalKbService } from "@/services/portalKbService";
import { AuthModal } from "@/components/portal/AuthModal";
import { DocumentListView } from "@/components/portal/DocumentListView";
import { DocumentUploadModal } from "@/components/portal/DocumentUploadModal";
import { DocumentDetailDrawer } from "@/components/portal/DocumentDetailDrawer";
import { DocumentEditorModal } from "@/components/portal/DocumentEditorModal";
import { Button } from "@/components/ui/Button";

export default function PortalPage() {
  const [currentUser, setCurrentUser] = useState<User | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceInfo[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string>("moc-mien-florist");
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

  // Operation notifications
  const [activeOpMessage, setActiveOpMessage] = useState<string | null>(null);

  // Initialize Auth
  useEffect(() => {
    const user = authService.getCurrentUser();
    const token = authService.getToken();
    const storedWs = authService.getActiveWorkspaceId();
    setActiveWorkspaceId(storedWs);

    if (user && token) {
      setCurrentUser(user);
      authService
        .getWorkspaces()
        .then((wsList) => {
          setWorkspaces(wsList);
          if (wsList.length > 0 && !wsList.some((w) => w.workspace_id === storedWs)) {
            setActiveWorkspaceId(wsList[0].workspace_id);
            authService.setActiveWorkspaceId(wsList[0].workspace_id);
          }
        })
        .catch(() => {
          // Fallback if session expired
          authService.logout();
          setCurrentUser(null);
        });
    } else {
      // Auto-login default owner in development or open modal
      authService
        .login("mocmien_owner", "Owner@123")
        .then((auth) => {
          setCurrentUser(auth.user);
          setWorkspaces(auth.workspaces);
          if (auth.workspaces.length > 0) {
            setActiveWorkspaceId(auth.workspaces[0].workspace_id);
          }
        })
        .catch(() => {
          setAuthModalOpen(true);
        });
    }
  }, []);

  // Fetch documents for active workspace
  const fetchDocuments = useCallback(async () => {
    if (!activeWorkspaceId) return;
    setLoading(true);
    setError(null);
    try {
      const idx = await portalKbService.listDocuments(activeWorkspaceId);
      setDocuments(idx.documents);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Không thể tải danh sách tài liệu");
    } finally {
      setLoading(false);
    }
  }, [activeWorkspaceId]);

  useEffect(() => {
    fetchDocuments();
  }, [fetchDocuments]);

  // Periodic polling for indexing status (S4)
  useEffect(() => {
    const hasActiveIndexing = documents.some(
      (d) => d.state === "indexing" || d.state === "pending"
    );
    if (!hasActiveIndexing) return;

    const interval = setInterval(() => {
      fetchDocuments();
    }, 2500);

    return () => clearInterval(interval);
  }, [documents, fetchDocuments]);

  const handleWorkspaceChange = (wsId: string) => {
    setActiveWorkspaceId(wsId);
    authService.setActiveWorkspaceId(wsId);
  };

  const handleAuthSuccess = (user: User, wsList: WorkspaceInfo[]) => {
    setCurrentUser(user);
    setWorkspaces(wsList);
    if (wsList.length > 0) {
      const target = wsList[0].workspace_id;
      setActiveWorkspaceId(target);
      authService.setActiveWorkspaceId(target);
    }
  };

  const handleLogout = () => {
    authService.logout();
    setCurrentUser(null);
    setWorkspaces([]);
    setDocuments([]);
    setAuthModalOpen(true);
  };

  const handleUploadSuccess = (handle: OperationHandle) => {
    setActiveOpMessage(`Tác vụ ${handle.op_id.slice(0, 8)} đã được lập lịch index.`);
    fetchDocuments();
    setTimeout(() => setActiveOpMessage(null), 4000);
  };

  const handleSaveEditSuccess = (handle: OperationHandle) => {
    setActiveOpMessage(`Đã lưu phiên bản mới và lập lịch index (Tác vụ ${handle.op_id.slice(0, 8)}).`);
    fetchDocuments();
    setTimeout(() => setActiveOpMessage(null), 4000);
  };

  const handleReindex = async (docId: string) => {
    try {
      const handle = await portalKbService.reindexDocument(
        activeWorkspaceId,
        docId,
        currentUser?.username || "owner"
      );
      setActiveOpMessage(`Đã gửi yêu cầu reindex cho ${docId} (Tác vụ: ${handle.op_id.slice(0, 8)}).`);
      fetchDocuments();
      setTimeout(() => setActiveOpMessage(null), 4000);
    } catch (err: unknown) {
      alert(err instanceof Error ? err.message : "Reindex thất bại");
    }
  };

  // RBAC Access Guard: check if role is staff or customer
  const isForbiddenRole = currentUser && currentUser.role !== "owner";

  return (
    <div className="min-h-screen bg-zinc-50 dark:bg-zinc-950 text-zinc-900 dark:text-zinc-100 flex flex-col font-sans">
      {/* Navigation & Header (S1) */}
      <header className="border-b border-zinc-200 dark:border-zinc-800 bg-white/80 dark:bg-zinc-900/80 backdrop-blur-md sticky top-0 z-40">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <Link href="/" className="font-bold text-base flex items-center gap-2">
              <span className="p-1.5 rounded-xl bg-blue-600 text-white text-sm">🏢</span>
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
                <span className="text-xs text-zinc-400 hidden sm:inline">Workspace:</span>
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
        {/* RBAC Violation Notice (403 Forbidden) */}
        {isForbiddenRole ? (
          <div className="py-16 text-center max-w-lg mx-auto">
            <div className="text-6xl mb-4">🚫</div>
            <h2 className="text-2xl font-bold text-red-600 dark:text-red-400 mb-2">
              403 - Quyền truy cập bị từ chối
            </h2>
            <p className="text-sm text-zinc-600 dark:text-zinc-400 mb-6 leading-relaxed">
              Trang <strong>Portal Khối Tri thức</strong> được thiết kế dành riêng cho{" "}
              <strong>Chủ doanh nghiệp (Owner)</strong> để quản lý tài liệu và chính sách. Tài khoản
              của bạn mang vai trò <strong>&apos;{currentUser.role}&apos;</strong>, do đó không có quyền
              truy cập hoặc sửa đổi kho tri thức theo quy định RBAC BizCare §1.4 &amp; §6.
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
        ) : (
          <>
            {/* Active Operation Banner (S4 status) */}
            {activeOpMessage && (
              <div className="mb-4 p-3 bg-blue-50 dark:bg-blue-950/40 border border-blue-200 dark:border-blue-900/60 rounded-xl text-xs text-blue-700 dark:text-blue-300 flex items-center justify-between animate-pulse">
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
