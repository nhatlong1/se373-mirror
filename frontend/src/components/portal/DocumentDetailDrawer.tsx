"use client";
import { ExternalLink, Link2, Pencil, RefreshCw, RotateCcw, Upload } from "lucide-react";

import React, { useState, useEffect, useCallback, useRef } from "react";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { SkeletonCard } from "@/components/ui/Skeleton";
import { SlideDrawer } from "@/components/ui/SlideDrawer";
import { LiveBanner } from "@/components/ui/LiveBanner";
import { SrLiveRegion } from "@/components/ui/SrLiveRegion";
import { ErrorRetryState } from "@/components/portal/config/shared";
import { TechnicalDetailsDisclosure } from "@/components/ui/TechnicalDetailsDisclosure";
import {
  getAuditEventLabel,
  getDocumentIndexStatusLabel,
  getDocumentStateLabel,
  getVersionStatusLabel,
} from "@/config/portalLabels";
import { portalKbService } from "@/services/portalKbService";
import {
  AuditEvent,
  DocumentManifest,
  DocumentMetadata,
  OperationEvent,
  ResolvedPortalStatus,
} from "@/types/portal";
import {
  formatChunkProgress,
  formatOperationActionLabel,
  formatOperationErrorCode,
  formatOperationStep,
  formatPortalStageLabel,
  getFileExtension,
  getOperationProgressPercent,
  isActiveOperationStatus,
  isEditableTextDoc,
  isTerminalOperationStatus,
  resolveDocumentPortalStatus,
} from "@/components/portal/portalStatus";

interface DocumentDetailDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  workspaceId: string;
  docId: string | null;
  latestOp?: OperationEvent | null;
  onEditClick?: (
    docId: string,
    versions?: { activeVersion: number; latestVersion: number }
  ) => void;
  onUploadNewVersionClick: (docId: string) => void;
  onReindexClick: (docId: string) => void;
  onRollbackClick: (docId: string, version: number) => void;
  onMetadataUpdated?: () => void;
}

const DEFAULT_AUDIT_LIMIT = 50;
const AUDIT_LIMIT_STEP = 50;
const MAX_AUDIT_LIMIT = 200;

function isTextPreviewable(docId: string): boolean {
  return isEditableTextDoc(docId) || getFileExtension(docId) === ".csv";
}

export function DocumentDetailDrawer({
  isOpen,
  onClose,
  workspaceId,
  docId,
  latestOp,
  onEditClick,
  onUploadNewVersionClick,
  onReindexClick,
  onRollbackClick,
  onMetadataUpdated,
}: DocumentDetailDrawerProps) {
  const [manifest, setManifest] = useState<DocumentManifest | null>(null);
  const [versions, setVersions] = useState<DocumentMetadata[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([]);
  const [auditLimit, setAuditLimit] = useState(DEFAULT_AUDIT_LIMIT);
  const [auditLoadingMore, setAuditLoadingMore] = useState(false);
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null);
  const [versionContent, setVersionContent] = useState<string | null>(null);
  const [loading, setLoading] = useState(Boolean(isOpen && docId));
  const [versionsLoading, setVersionsLoading] = useState(Boolean(isOpen && docId));
  const [auditLoading, setAuditLoading] = useState(Boolean(isOpen && docId));
  const [contentLoading, setContentLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [versionsError, setVersionsError] = useState<string | null>(null);
  const [versionsRetrying, setVersionsRetrying] = useState(false);
  const [auditError, setAuditError] = useState<string | null>(null);
  const [auditRetrying, setAuditRetrying] = useState(false);
  const [contentError, setContentError] = useState<string | null>(null);
  const [sourceUrlInput, setSourceUrlInput] = useState("");
  const [showQuote, setShowQuote] = useState(true);
  const [savingUrl, setSavingUrl] = useState(false);
  const [savingShowQuote, setSavingShowQuote] = useState(false);
  const [urlError, setUrlError] = useState<string | null>(null);
  const [urlSavedMsg, setUrlSavedMsg] = useState<string | null>(null);

  const docReqRef = useRef(0);
  const versionsReqRef = useRef(0);
  const auditReqRef = useRef(0);
  const contentReqRef = useRef(0);

  // Keep the document id visible during the drawer's 240ms exit animation,
  // even after the parent clears `docId` to close.
  const [lastDocId, setLastDocId] = useState<string | null>(docId);
  if (docId && docId !== lastDocId) {
    setLastDocId(docId);
  }
  const displayDocId = docId ?? lastDocId;

  const loadVersionContent = useCallback(
    async (
      v: number,
      targetDocId: string,
      options?: { keepErrorWhileLoading?: boolean }
    ) => {
      const reqId = ++contentReqRef.current;
      if (!isTextPreviewable(targetDocId)) {
        setContentError(null);
        setVersionContent(
          "(Tệp định dạng nhị phân PDF/XLSX — không hỗ trợ xem trước trực tiếp dạng văn bản thuần)"
        );
        return;
      }
      setContentLoading(true);
      if (!options?.keepErrorWhileLoading) {
        setContentError(null);
      }
      try {
        const text = await portalKbService.readVersionContent(
          workspaceId,
          targetDocId,
          v
        );
        if (reqId !== contentReqRef.current) return;
        setVersionContent(text);
        setContentError(null);
      } catch (err: unknown) {
        if (reqId !== contentReqRef.current) return;
        setVersionContent(null);
        setContentError(
          err instanceof Error
            ? err.message
            : "Không thể xem trước nội dung tệp hoặc đã xảy ra lỗi tải"
        );
      } finally {
        if (reqId === contentReqRef.current) {
          setContentLoading(false);
        }
      }
    },
    [workspaceId]
  );

  const terminalOpKey =
    latestOp && isTerminalOperationStatus(latestOp.status)
      ? `${latestOp.op_id}:${latestOp.status}:${latestOp.seq}`
      : "";

  const fetchKey = isOpen && docId ? `${workspaceId}:${docId}:${terminalOpKey}` : "";
  const [prevFetchKey, setPrevFetchKey] = useState(fetchKey);
  if (prevFetchKey !== fetchKey) {
    setPrevFetchKey(fetchKey);
    setAuditLimit(DEFAULT_AUDIT_LIMIT);
    setAuditLoadingMore(false);
    if (fetchKey) {
      setManifest(null);
      setError(null);
      setVersions([]);
      setVersionsError(null);
      setVersionsLoading(true);
      setAuditEvents([]);
      setAuditError(null);
      setAuditLoading(true);
      setVersionContent(null);
      setContentError(null);
      setSelectedVersion(null);
      setLoading(true);
    }
  }

  const fetchDocument = useCallback(() => {
    if (!isOpen || !docId) return Promise.resolve();

    const docReqId = ++docReqRef.current;
    const versionsReqId = ++versionsReqRef.current;
    const auditReqId = ++auditReqRef.current;

    const docPromise = portalKbService.getDocument(workspaceId, docId).then(
      (docManifest) => {
        if (docReqId !== docReqRef.current) return;

        setError(null);
        setManifest(docManifest);
        setSourceUrlInput(docManifest.source_url ?? "");
        setShowQuote(docManifest.show_quote ?? true);
        setUrlError(null);
        setUrlSavedMsg(null);

        const v = docManifest.active_version || docManifest.latest_version || 1;
        setSelectedVersion(v);
        setLoading(false);
        void loadVersionContent(v, docId);
      },
      (err: unknown) => {
        if (docReqId !== docReqRef.current) return;
        setError(
          err instanceof Error ? err.message : "Không thể tải chi tiết tài liệu"
        );
        setLoading(false);
      }
    );

    const versionsPromise = portalKbService.listVersions(workspaceId, docId).then(
      (vers) => {
        if (versionsReqId !== versionsReqRef.current) return;
        setVersions(vers);
        setVersionsError(null);
        setVersionsLoading(false);
      },
      (err: unknown) => {
        if (versionsReqId !== versionsReqRef.current) return;
        setVersions([]);
        setVersionsError(
          err instanceof Error ? err.message : "Không thể tải lịch sử phiên bản"
        );
        setVersionsLoading(false);
      }
    );

    const auditPromise = portalKbService
      .listAuditEvents(workspaceId, docId, DEFAULT_AUDIT_LIMIT)
      .then(
      (audits) => {
        if (auditReqId !== auditReqRef.current) return;
        setAuditEvents(audits);
        setAuditError(null);
        setAuditLoading(false);
      },
      (err: unknown) => {
        if (auditReqId !== auditReqRef.current) return;
        setAuditEvents([]);
        setAuditError(
          err instanceof Error ? err.message : "Không thể tải nhật ký kiểm toán"
        );
        setAuditLoading(false);
      }
    );

    return Promise.all([docPromise, versionsPromise, auditPromise]).then(() => undefined);
  }, [isOpen, docId, workspaceId, loadVersionContent]);

  const loadDocument = useCallback(async () => {
    if (!isOpen || !docId) return;
    setLoading(true);
    setVersionsLoading(true);
    setAuditLoading(true);
    await fetchDocument();
  }, [isOpen, docId, fetchDocument]);

  useEffect(() => {
    if (!isOpen || !docId) return;
    void fetchDocument();

    return () => {
      docReqRef.current += 1;
      versionsReqRef.current += 1;
      auditReqRef.current += 1;
      contentReqRef.current += 1;
    };
  }, [isOpen, docId, terminalOpKey, fetchDocument]);

  const retryVersions = useCallback(async () => {
    if (!displayDocId) return;
    const reqId = ++versionsReqRef.current;
    setVersionsRetrying(true);
    try {
      const vers = await portalKbService.listVersions(workspaceId, displayDocId);
      if (reqId !== versionsReqRef.current) return;
      setVersions(vers);
      setVersionsError(null);
    } catch (err: unknown) {
      if (reqId !== versionsReqRef.current) return;
      setVersionsError(
        err instanceof Error ? err.message : "Không thể tải lịch sử phiên bản"
      );
    } finally {
      if (reqId === versionsReqRef.current) {
        setVersionsRetrying(false);
      }
    }
  }, [workspaceId, displayDocId]);

  const retryAuditEvents = useCallback(async () => {
    if (!displayDocId) return;
    const reqId = ++auditReqRef.current;
    setAuditRetrying(true);
    try {
      const audits = await portalKbService.listAuditEvents(
        workspaceId,
        displayDocId,
        auditLimit
      );
      if (reqId !== auditReqRef.current) return;
      setAuditEvents(audits);
      setAuditError(null);
    } catch (err: unknown) {
      if (reqId !== auditReqRef.current) return;
      setAuditError(
        err instanceof Error ? err.message : "Không thể tải nhật ký kiểm toán"
      );
    } finally {
      if (reqId === auditReqRef.current) {
        setAuditRetrying(false);
      }
    }
  }, [workspaceId, displayDocId, auditLimit]);

  const handleLoadMoreAuditEvents = useCallback(async () => {
    if (!isOpen || !docId) return;
    if (
      auditLoading ||
      auditLoadingMore ||
      auditRetrying ||
      auditLimit >= MAX_AUDIT_LIMIT ||
      auditEvents.length < auditLimit
    ) {
      return;
    }
    const nextLimit = Math.min(MAX_AUDIT_LIMIT, auditLimit + AUDIT_LIMIT_STEP);
    const reqId = ++auditReqRef.current;
    setAuditLoadingMore(true);
    try {
      const audits = await portalKbService.listAuditEvents(
        workspaceId,
        docId,
        nextLimit
      );
      if (reqId !== auditReqRef.current) return;
      setAuditEvents(audits);
      setAuditLimit(nextLimit);
      setAuditError(null);
    } catch (err: unknown) {
      if (reqId !== auditReqRef.current) return;
      setAuditError(
        err instanceof Error ? err.message : "Không thể tải nhật ký kiểm toán"
      );
    } finally {
      if (reqId === auditReqRef.current) {
        setAuditLoadingMore(false);
      }
    }
  }, [
    isOpen,
    docId,
    workspaceId,
    auditLoading,
    auditLoadingMore,
    auditRetrying,
    auditLimit,
    auditEvents.length,
  ]);

  const isDeleted = (manifest?.state || "").toUpperCase() === "DELETED";

  const handleSaveSourceUrl = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!displayDocId || !manifest) return;
    const trimmed = sourceUrlInput.trim();
    if (trimmed.length > 0 && !/^https?:\/\/\S+$/i.test(trimmed)) {
      setUrlError("URL phải bắt đầu bằng http:// hoặc https:// và không chứa khoảng trắng.");
      setUrlSavedMsg(null);
      return;
    }
    setSavingUrl(true);
    setUrlError(null);
    setUrlSavedMsg(null);
    try {
      const updated = await portalKbService.updateDocumentMetadata(
        workspaceId,
        displayDocId,
        { source_url: trimmed || null }
      );
      setManifest(updated);
      setSourceUrlInput(updated.source_url ?? "");
      setShowQuote(updated.show_quote ?? true);
      setUrlSavedMsg(
        updated.source_url
          ? "Đã lưu URL nguồn. Khách hàng có thể bấm mở trực tiếp từ trích dẫn."
          : "Đã gỡ URL nguồn. Trích dẫn sẽ hiển thị dạng tài liệu nội bộ."
      );
      onMetadataUpdated?.();
    } catch (err: unknown) {
      setUrlError(
        err instanceof Error ? err.message : "Không thể cập nhật URL nguồn."
      );
    } finally {
      setSavingUrl(false);
    }
  };

  const handleToggleShowQuote = async (nextValue: boolean) => {
    if (!displayDocId || !manifest) return;
    setSavingShowQuote(true);
    setUrlError(null);
    setUrlSavedMsg(null);
    try {
      const updated = await portalKbService.updateDocumentMetadata(
        workspaceId,
        displayDocId,
        { show_quote: nextValue }
      );
      setManifest(updated);
      setShowQuote(updated.show_quote ?? nextValue);
      setUrlSavedMsg(
        nextValue
          ? "Đã bật hiển thị đoạn trích nguyên văn (quote) cho khách hàng."
          : "Đã ẩn đoạn trích nguyên văn (quote) khỏi API và khung chat khách hàng."
      );
      onMetadataUpdated?.();
    } catch (err: unknown) {
      setUrlError(
        err instanceof Error
          ? err.message
          : "Không thể cập nhật tùy chọn hiển thị đoạn trích."
      );
    } finally {
      setSavingShowQuote(false);
    }
  };

  const activeMeta: DocumentMetadata | null =
    versions.find((v) => v.version === manifest?.active_version) ||
    (versions.length > 0 ? versions[versions.length - 1] : null);

  const resolved: ResolvedPortalStatus = manifest
    ? resolveDocumentPortalStatus(manifest, latestOp)
    : { status: "pending" };

  const errorCode = resolved.errorCode || null;
  const errorCodeLabel = formatOperationErrorCode(errorCode);
  const errorMessage = resolved.errorReason || manifest?.last_error?.message || null;
  const errorStage = resolved.errorStage || manifest?.last_error?.stage || null;
  const errorStageLabel = formatPortalStageLabel(errorStage) || errorStage;
  const errorAt = resolved.errorAt || manifest?.last_error?.at || null;
  const stageText = formatPortalStageLabel(resolved.stage);
  const stepText = formatOperationStep(resolved.stageIndex, resolved.stageCount);
  const chunkText = formatChunkProgress(resolved.progress);
  const progressPercent = getOperationProgressPercent(
    resolved.stageIndex,
    resolved.stageCount,
    resolved.progress
  );
  const isOpInProgress = Boolean(
    latestOp &&
      isActiveOperationStatus(latestOp.status) &&
      (resolved.status === "indexing" || resolved.status === "pending")
  );
  const activeActionLabel = formatOperationActionLabel(resolved.operationKind);
  const stepAndStageText = [stepText, stageText].filter(Boolean).join(" · ");
  const canLoadMoreAudit =
    !auditLoading &&
    !auditLoadingMore &&
    !auditRetrying &&
    !auditError &&
    auditLimit < MAX_AUDIT_LIMIT &&
    auditEvents.length >= auditLimit;

  return (
    <SlideDrawer
      isOpen={isOpen && Boolean(docId)}
      onClose={onClose}
      title="Chi tiết Tài liệu Tri thức"
      subtitle={displayDocId ? <span className="font-mono">{displayDocId}</span> : undefined}
      ariaLabel="Chi tiết Tài liệu Tri thức"
      maxWidthClassName="max-w-2xl"
      bodyClassName="space-y-6"
    >
      <SrLiveRegion message={loading ? "Đang tải chi tiết tài liệu..." : ""} />
      {loading && !manifest && !error ? (
        <div className="space-y-4" aria-busy="true">
          <SkeletonCard />
          <SkeletonCard />
        </div>
      ) : error ? (
        <ErrorRetryState
          title="Không thể tải chi tiết tài liệu"
          message={error}
          onRetry={loadDocument}
          retrying={loading}
        />
      ) : manifest ? (
        <>
          {/* Quick Actions */}
          {!isDeleted && (
            <div className="flex flex-wrap items-center gap-2">
              {displayDocId && isEditableTextDoc(displayDocId) && onEditClick && (
                <Button
                  size="sm"
                  onClick={() =>
                    onEditClick(displayDocId, {
                      activeVersion: manifest.active_version,
                      latestVersion: manifest.latest_version,
                    })
                  }
                >
                  <span className="inline-flex items-center gap-1.5">
                    <Pencil className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                    Chỉnh sửa nội dung
                  </span>
                </Button>
              )}
              <Button
                size="sm"
                variant={
                  displayDocId && isEditableTextDoc(displayDocId) && onEditClick
                    ? "outline"
                    : "primary"
                }
                onClick={() => displayDocId && onUploadNewVersionClick(displayDocId)}
              >
                <span className="inline-flex items-center gap-1.5">
                  <Upload className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                  Tải phiên bản mới
                </span>
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => displayDocId && onReindexClick(displayDocId)}
              >
                <span className="inline-flex items-center gap-1.5">
                  <RefreshCw className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                  Index lại
                </span>
              </Button>
            </div>
          )}

          {/* Live Operation Progress Card */}
          {isOpInProgress && (
            <div className="space-y-2 rounded-xl border border-status-high/30 bg-status-high/[0.08] p-3.5 text-xs text-ink">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-semibold text-status-high">
                  {resolved.status === "pending"
                    ? `Đang chờ ${activeActionLabel}`
                    : `Đang ${activeActionLabel}`}
                  {stepAndStageText ? ` · ${stepAndStageText}` : "..."}
                </div>
                <div className="text-[11px] font-medium tabular-nums text-ink-soft">
                  {chunkText
                    ? `${chunkText}${progressPercent !== null ? ` (${progressPercent}%)` : ""}`
                    : progressPercent !== null
                    ? `${progressPercent}%`
                    : ""}
                </div>
              </div>
              {progressPercent !== null && (
                <div
                  role="progressbar"
                  aria-label="Tiến độ xử lý tài liệu"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={progressPercent}
                  className="h-2 w-full overflow-hidden rounded-full bg-surface"
                >
                  <div
                    className="h-full rounded-full bg-status-high motion-safe:transition-[width] motion-safe:duration-200"
                    style={{ width: `${progressPercent}%` }}
                  />
                </div>
              )}
            </div>
          )}

          {/* Error reason banner if index failed */}
          {resolved.status === "failed" && errorMessage && (
            <div className="space-y-1 rounded-lg border border-status-urgent/30 bg-status-urgent/[0.08] p-3 text-xs text-status-urgent">
              <div>
                <span className="font-semibold">Lỗi index gần nhất:</span>{" "}
                {errorMessage}
              </div>
              {errorCode && (
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span className="font-semibold">Mã lỗi:</span>
                  <code className="rounded border border-status-urgent/25 bg-surface/60 px-1.5 py-0.5 font-mono text-[10px] font-semibold">
                    {errorCode}
                  </code>
                  {errorCodeLabel && errorCodeLabel !== errorCode && (
                    <span className="opacity-90">— {errorCodeLabel}</span>
                  )}
                </div>
              )}
              {(errorStageLabel || errorAt) && (
                <div className="text-[11px] opacity-90">
                  {errorStageLabel ? `Giai đoạn: ${errorStageLabel}` : ""}
                  {errorStageLabel && errorAt ? " • " : ""}
                  {errorAt
                    ? `Thời điểm: ${new Date(errorAt).toLocaleString("vi-VN")}`
                    : ""}
                </div>
              )}
            </div>
          )}

          {/* Metadata Card */}
          <div className="space-y-2 rounded-xl border border-edgeHair bg-surface-subtle p-4 text-xs text-ink-soft">
            <div className="mb-1 text-[13px] font-semibold text-ink">
              Thông tin chung
            </div>
            <div className="grid grid-cols-2 gap-x-4 gap-y-2">
              <div>
                <span className="text-ink-mute">Trạng thái:</span>{" "}
                <Badge
                  variant={
                    resolved.status === "indexed"
                      ? "success"
                      : resolved.status === "failed"
                      ? "danger"
                      : resolved.status === "deleted"
                      ? "info"
                      : "warning"
                  }
                  pulseDot={resolved.status === "indexing"}
                >
                  {getDocumentIndexStatusLabel(resolved.status)}
                  {(resolved.status === "indexing" || isOpInProgress) && stepAndStageText
                    ? ` - ${stepAndStageText}`
                    : ` (${getDocumentStateLabel(manifest.state)})`}
                </Badge>
              </div>
              <div>
                <span className="text-ink-mute">Phiên bản hiện tại:</span>{" "}
                {manifest.active_version > 0 ? (
                  <>
                    <span className="font-bold">v{manifest.active_version}</span>{" "}
                    (mới nhất: v{manifest.latest_version})
                  </>
                ) : (
                  <span>
                    Chưa áp dụng (mới nhất:{" "}
                    <span className="font-bold">v{manifest.latest_version}</span>)
                  </span>
                )}
              </div>
              <div>
                <span className="text-ink-mute">Tên tệp gốc:</span>{" "}
                <span className="font-medium">
                  {activeMeta?.filename || manifest.doc_id}
                </span>
              </div>
              <div>
                <span className="text-ink-mute">Kích thước:</span>{" "}
                <span>
                  {activeMeta
                    ? `${(activeMeta.size_bytes / 1024).toFixed(1)} KB (${activeMeta.size_bytes} bytes)`
                    : "Không rõ"}
                </span>
              </div>
              <div>
                <span className="text-ink-mute">Người khởi tạo / tải:</span>{" "}
                <span className="font-semibold">
                  {activeMeta?.created_by || "Hệ thống"}
                </span>
              </div>
              <div>
                <span className="text-ink-mute">Thời điểm cập nhật:</span>{" "}
                <span>
                  {new Date(manifest.updated_at).toLocaleString("vi-VN")}
                </span>
              </div>
            </div>
            <TechnicalDetailsDisclosure className="border-t border-edgeHair pt-2">
              <dl className="space-y-1.5">
                <div>
                  <dt className="text-ink-mute">Mã kiểm tra nội dung (SHA-256)</dt>
                  <dd className="select-all break-all font-mono text-ink">
                    {activeMeta?.sha256 || manifest.active_sha256 || manifest.latest_sha256 || "—"}
                  </dd>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <div>
                    <dt className="text-ink-mute">Trạng thái hệ thống (state)</dt>
                    <dd className="font-mono text-ink">{manifest.state}</dd>
                  </div>
                  <div>
                    <dt className="text-ink-mute">Mã khóa tài liệu (doc_key)</dt>
                    <dd className="break-all font-mono text-ink">{manifest.doc_key}</dd>
                  </div>
                </div>
              </dl>
            </TechnicalDetailsDisclosure>
          </div>

          {/* Public Source URL Configuration */}
          {!isDeleted && (
            <form
              onSubmit={handleSaveSourceUrl}
              className="space-y-2.5 rounded-xl border border-edgeHair bg-surface p-4 text-xs"
            >
              <div className="flex items-center justify-between gap-2">
                <label
                  htmlFor="drawer-source-url"
                  className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-ink"
                >
                  <Link2 className="h-3.5 w-3.5 text-accent-ink" strokeWidth={2} aria-hidden="true" />
                  URL trang tài liệu (cho trích dẫn)
                </label>
                {manifest.source_url ? (
                  <a
                    href={manifest.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 text-[11px] font-medium text-accent-ink hover:underline"
                  >
                    Mở thử
                    <ExternalLink className="h-3 w-3" strokeWidth={2} aria-hidden="true" />
                  </a>
                ) : (
                  <span className="rounded-full border border-edgeHair bg-surface-subtle px-2 py-0.5 text-[10px] font-medium text-ink-mute">
                    Tài liệu nội bộ
                  </span>
                )}
              </div>
              <p className="text-[11px] leading-relaxed text-ink-soft">
                Nhập link trang chính thức trên website doanh nghiệp. Cập nhật có hiệu lực ngay, không cần index lại. Nếu để trống, khung chat vẫn hiển thị tên tài liệu và đoạn trích nguyên văn.
              </p>
              <div className="flex flex-col gap-2 sm:flex-row">
                <input
                  id="drawer-source-url"
                  type="url"
                  value={sourceUrlInput}
                  onChange={(e) => {
                    setSourceUrlInput(e.target.value);
                    setUrlError(null);
                    setUrlSavedMsg(null);
                  }}
                  placeholder="https://website-cua-ban.vn/chinh-sach-doi-tra"
                  className="min-w-0 flex-1 rounded-lg border border-edgeControl bg-surface px-3 py-1.5 text-xs text-ink placeholder:text-ink-mute focus-visible:border-accent bizcare-focus"
                />
                <div className="flex items-center gap-1.5">
                  <Button
                    type="submit"
                    size="sm"
                    disabled={savingUrl || sourceUrlInput.trim() === (manifest.source_url ?? "")}
                  >
                    {savingUrl ? "Đang lưu..." : "Lưu URL"}
                  </Button>
                  {manifest.source_url && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={savingUrl}
                      onClick={async () => {
                        if (!displayDocId) return;
                        setSavingUrl(true);
                        setUrlError(null);
                        setUrlSavedMsg(null);
                        try {
                          const updated = await portalKbService.updateDocumentMetadata(
                            workspaceId,
                            displayDocId,
                            { source_url: null }
                          );
                          setManifest(updated);
                          setSourceUrlInput("");
                          setShowQuote(updated.show_quote ?? true);
                          setUrlSavedMsg(
                            "Đã gỡ URL nguồn. Trích dẫn sẽ hiển thị dạng tài liệu nội bộ."
                          );
                          onMetadataUpdated?.();
                        } catch (err: unknown) {
                          setUrlError(
                            err instanceof Error
                              ? err.message
                              : "Không thể gỡ URL nguồn."
                          );
                        } finally {
                          setSavingUrl(false);
                        }
                      }}
                    >
                      Gỡ URL
                    </Button>
                  )}
                </div>
              </div>
              <div className="flex items-start justify-between gap-3 border-t border-edgeHair pt-2.5">
                <label
                  htmlFor="drawer-show-quote"
                  className="cursor-pointer space-y-0.5"
                >
                  <div className="text-[12px] font-medium text-ink">
                    Cho phép xem đoạn trích nguyên văn
                  </div>
                  <div className="text-[11px] leading-relaxed text-ink-soft">
                    Khi tắt, nội dung đoạn trích (quote) sẽ bị loại bỏ khỏi API trả lời và ẩn nút “Trích dẫn” trên khung chat khách hàng.
                  </div>
                </label>
                <input
                  id="drawer-show-quote"
                  type="checkbox"
                  checked={showQuote}
                  disabled={savingShowQuote || savingUrl}
                  onChange={(e) => handleToggleShowQuote(e.target.checked)}
                  className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer rounded border-edgeControl accent-accent disabled:cursor-not-allowed disabled:opacity-60"
                />
              </div>
              {urlError && (
                <LiveBanner tone="error" className="px-2.5 py-1.5 text-[11px]">
                  {urlError}
                </LiveBanner>
              )}
              {urlSavedMsg && (
                <LiveBanner tone="success" className="px-2.5 py-1.5 text-[11px]">
                  {urlSavedMsg}
                </LiveBanner>
              )}
            </form>
          )}

          {/* Version History Table */}
          <div>
            <div className="mb-2 text-[13px] font-semibold text-ink">
              Lịch sử phiên bản{versionsError || versionsLoading ? "" : ` (${versions.length})`}
            </div>
            {versionsError ? (
              <ErrorRetryState
                title="Không thể tải lịch sử phiên bản"
                message={versionsError}
                onRetry={retryVersions}
                retrying={versionsRetrying}
              />
            ) : (
            <div className="overflow-hidden rounded-xl border border-edgeHair text-xs">
              <table className="w-full text-left">
                <caption className="sr-only">Lịch sử phiên bản tài liệu</caption>
                <thead className="border-b border-edgeHair bg-surface-subtle font-semibold text-ink-soft">
                  <tr>
                    <th scope="col" className="py-2 px-3">Phiên bản</th>
                    <th scope="col" className="py-2 px-3">Người tải / sửa</th>
                    <th scope="col" className="py-2 px-3">Thời điểm</th>
                    <th scope="col" className="py-2 px-3">Trạng thái</th>
                    <th scope="col" className="py-2 px-3 text-right">Khôi phục</th>
                    <th scope="col" className="py-2 px-3 text-right">Xem nội dung</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-edgeHair ">
                  {versionsLoading ? (
                    <tr>
                      <td
                        colSpan={6}
                        className="py-4 text-center text-ink-mute"
                      >
                        Đang tải lịch sử phiên bản...
                      </td>
                    </tr>
                  ) : versions.length === 0 ? (
                    <tr>
                      <td
                        colSpan={6}
                        className="py-4 text-center text-ink-mute"
                      >
                        Chưa có bản ghi phiên bản
                      </td>
                    </tr>
                  ) : (
                    versions.map((ver) => {
                      const stateUpper = (manifest.state || "").toUpperCase();
                      const isActiveVersion =
                        ver.version === manifest.active_version &&
                        stateUpper === "ACTIVE";
                      const verStatus = isActiveVersion
                        ? "active"
                        : stateUpper === "RETRACTED" &&
                          ver.version === manifest.active_version
                        ? "retracted"
                        : stateUpper === "DELETED"
                        ? "deleted"
                        : ver.version === manifest.latest_version &&
                          stateUpper === "STORED"
                        ? resolved.status === "failed"
                          ? "failed"
                          : "pending"
                        : "superseded";

                      return (
                        <tr
                          key={ver.version}
                          className={`motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle ${
                            selectedVersion === ver.version
                              ? "bg-accent-soft"
                              : ""
                          }`}
                        >
                          <td className="py-2 px-3 font-bold">
                            v{ver.version}
                          </td>
                          <td className="py-2 px-3">{ver.created_by}</td>
                          <td className="py-2 px-3 text-ink-mute">
                            {new Date(ver.created_at).toLocaleString("vi-VN")}
                          </td>
                          <td className="py-2 px-3">
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                verStatus === "active"
                                  ? "bg-status-success/15 text-status-success"
                                  : verStatus === "failed"
                                  ? "bg-status-urgent/10 text-status-urgent"
                                  : verStatus === "pending"
                                  ? "bg-status-high/10 text-status-high"
                                  : "bg-surface-subtle text-ink-soft"
                              }`}
                            >
                              {getVersionStatusLabel(verStatus)}
                            </span>
                          </td>
                          <td className="py-2 px-3 text-right">
                            {!isActiveVersion && stateUpper !== "DELETED" ? (
                              <button
                                type="button"
                                onClick={() => {
                                  if (!displayDocId) return;
                                  onRollbackClick(displayDocId, ver.version);
                                }}
                                title={`Khôi phục phiên bản v${ver.version}`}
                                aria-label={`Khôi phục phiên bản v${ver.version}`}
                                className="inline-flex cursor-pointer items-center justify-end rounded p-1 text-ink-soft motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-accent-ink bizcare-focus"
                              >
                                <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                              </button>
                            ) : (
                              <span className="text-ink-mute">—</span>
                            )}
                          </td>
                          <td className="py-2 px-3 text-right">
                            <button
                              type="button"
                              onClick={() => {
                                if (!displayDocId) return;
                                setSelectedVersion(ver.version);
                                loadVersionContent(ver.version, displayDocId);
                              }}
                              className="cursor-pointer rounded text-xs font-semibold text-accent-ink motion-safe:transition-colors motion-safe:duration-150 hover:text-accent-hover bizcare-focus"
                            >
                              {selectedVersion === ver.version
                                ? "● Đang xem"
                                : "Xem"}
                            </button>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
            )}
          </div>

          {/* Content Preview */}
          <div>
            <div className="mb-2 flex items-center justify-between">
              <span className="text-[13px] font-semibold text-ink">
                Xem trước nội dung (Phiên bản v
                {selectedVersion ??
                  (manifest.active_version || manifest.latest_version || 1)}
                )
              </span>
              {contentLoading && !contentError && (
                <span className="text-[11px] text-ink-mute">
                  Đang tải nội dung...
                </span>
              )}
            </div>
            {contentError ? (
              <ErrorRetryState
                title="Không thể xem trước nội dung"
                message={contentError}
                onRetry={() => {
                  if (!displayDocId) return;
                  const targetVersion =
                    selectedVersion ??
                    (manifest.active_version || manifest.latest_version || 1);
                  loadVersionContent(targetVersion, displayDocId, {
                    keepErrorWhileLoading: true,
                  });
                }}
                retrying={contentLoading}
              />
            ) : (
              <div className="bizcare-scroll max-h-60 select-text overflow-y-auto whitespace-pre-wrap rounded-xl border border-edgeHair bg-surface-subtle p-4 font-mono text-xs leading-relaxed text-ink-soft">
                {versionContent || "(Đang tải nội dung...)"}
              </div>
            )}
          </div>

          {/* Append-only Audit Trail */}
          <div>
            <div className="mb-2 flex items-center justify-between gap-2">
              <div className="text-[13px] font-semibold text-ink">
                Nhật ký hoạt động{auditError || auditLoading ? "" : ` (${auditEvents.length})`}
              </div>
              {!auditError && !auditLoading && auditEvents.length > 0 && (
                <span className="text-[11px] text-ink-mute">
                  Giới hạn {auditLimit}/{MAX_AUDIT_LIMIT}
                </span>
              )}
            </div>
            {auditError ? (
              <ErrorRetryState
                title="Không thể tải nhật ký kiểm toán"
                message={auditError}
                onRetry={retryAuditEvents}
                retrying={auditRetrying}
              />
            ) : (
            <div className="overflow-hidden rounded-xl border border-edgeHair text-xs">
              {auditLoading ? (
                <div className="p-4 text-center text-ink-mute">
                  Đang tải nhật ký hoạt động...
                </div>
              ) : auditEvents.length === 0 ? (
                <div className="p-4 text-center text-ink-mute">
                  Chưa có hoạt động nào được ghi nhận.
                </div>
              ) : (
                <>
                  <div className="divide-y divide-edgeHair">
                    {auditEvents.map((evt) => (
                      <div
                        key={evt.event_id}
                        className="space-y-1.5 p-3"
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="space-y-0.5">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="rounded bg-surface-subtle px-1.5 py-0.5 text-[10px] font-semibold text-ink-soft">
                                {getAuditEventLabel(evt.event)}
                              </span>
                              <span className="font-semibold text-ink">
                                v{evt.version}
                              </span>
                              <span className="text-ink-mute">
                                ({getDocumentStateLabel(evt.from_state)} → {getDocumentStateLabel(evt.to_state)})
                              </span>
                            </div>
                            <div className="text-[11px] text-ink-mute">
                              Thực hiện bởi{" "}
                              <span className="font-semibold text-ink">
                                {evt.actor}
                              </span>
                            </div>
                          </div>
                          <div className="whitespace-nowrap text-[11px] text-ink-mute">
                            {new Date(evt.at).toLocaleString("vi-VN")}
                          </div>
                        </div>
                        <TechnicalDetailsDisclosure>
                          <dl className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                            <div>
                              <dt className="text-ink-mute">Mã sự kiện (event)</dt>
                              <dd className="font-mono text-ink">{evt.event}</dd>
                            </div>
                            <div>
                              <dt className="text-ink-mute">Chuyển trạng thái (from_state → to_state)</dt>
                              <dd className="font-mono text-ink">
                                {evt.from_state} → {evt.to_state}
                              </dd>
                            </div>
                            {evt.sha256 && (
                              <div className="sm:col-span-2">
                                <dt className="text-ink-mute">SHA-256</dt>
                                <dd className="break-all font-mono text-ink">{evt.sha256}</dd>
                              </div>
                            )}
                          </dl>
                        </TechnicalDetailsDisclosure>
                      </div>
                    ))}
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-edgeHair bg-surface-subtle/60 px-3 py-2">
                    <span className="text-[11px] text-ink-mute">
                      {auditLimit >= MAX_AUDIT_LIMIT
                        ? `Đã đạt giới hạn tối đa ${MAX_AUDIT_LIMIT} sự kiện.`
                        : auditEvents.length < auditLimit
                        ? `Đã hiển thị toàn bộ ${auditEvents.length} sự kiện.`
                        : `Đang hiển thị ${auditEvents.length} sự kiện gần nhất.`}
                    </span>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={handleLoadMoreAuditEvents}
                      disabled={!canLoadMoreAudit}
                    >
                      {auditLoadingMore
                        ? "Đang tải thêm..."
                        : auditLimit >= MAX_AUDIT_LIMIT
                        ? `Đã đạt tối đa (${MAX_AUDIT_LIMIT})`
                        : `Tải thêm nhật ký (tối đa ${Math.min(MAX_AUDIT_LIMIT, auditLimit + AUDIT_LIMIT_STEP)})`}
                    </Button>
                  </div>
                </>
              )}
            </div>
            )}
          </div>
        </>
      ) : null}
    </SlideDrawer>
  );
}
