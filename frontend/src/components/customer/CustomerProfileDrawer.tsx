"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Clock, ShieldAlert, Trash2, UserRound, UserX } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { SlideDrawer } from "@/components/ui/SlideDrawer";
import { ErrorRetryState, LoadingRow, Notice, formatDateTime } from "@/components/portal/config/shared";
import { CustomerProfileApiError, customerProfileService } from "@/services/customerProfileService";
import { CustomerProfileResponse, DeleteProfileResponse } from "@/types/customerProfile";

export interface CustomerProfileDrawerProps {
  isOpen: boolean;
  workspaceId: string;
  customerId: string | null;
  onClose: () => void;
  onDeleted?: (response: DeleteProfileResponse) => void;
}

interface LoadErrorState {
  status: number | null;
  message: string;
}

function formatAttributeValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) {
    return value.map((item) => formatAttributeValue(item)).join(", ");
  }
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function DetailRow({
  label,
  value,
  mono = false,
}: {
  label: string;
  value: React.ReactNode;
  mono?: boolean;
}) {
  return (
    <div className="flex items-start justify-between gap-4 py-1.5 text-xs">
      <dt className="shrink-0 text-ink-mute">{label}</dt>
      <dd
        className={
          mono
            ? "min-w-0 break-all text-right font-mono text-ink tabular-nums"
            : "min-w-0 break-words text-right font-medium text-ink"
        }
      >
        {value}
      </dd>
    </div>
  );
}

export function CustomerProfileDrawer({
  isOpen,
  workspaceId,
  customerId,
  onClose,
  onDeleted,
}: CustomerProfileDrawerProps) {
  const normalizedCustomerId = customerId?.trim() || null;
  const activeKey = isOpen && normalizedCustomerId ? `${workspaceId}::${normalizedCustomerId}` : null;

  const [prevActiveKey, setPrevActiveKey] = useState<string | null>(activeKey);
  const [profile, setProfile] = useState<CustomerProfileResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(Boolean(activeKey));
  const [loadError, setLoadError] = useState<LoadErrorState | null>(null);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deleteResult, setDeleteResult] = useState<DeleteProfileResponse | null>(null);
  const reqIdRef = useRef(0);
  const confirmBoxRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (confirmingDelete) {
      confirmBoxRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    }
  }, [confirmingDelete]);

  if (prevActiveKey !== activeKey) {
    setPrevActiveKey(activeKey);
    setProfile(null);
    setLoadError(null);
    setConfirmingDelete(false);
    setDeleting(false);
    setDeleteError(null);
    setDeleteResult(null);
    setLoading(Boolean(activeKey));
  }

  const fetchProfile = useCallback(
    (wsId: string, custId: string) => {
      const reqId = ++reqIdRef.current;
      return customerProfileService
        .getProfile(wsId, custId)
        .then((data) => {
          if (reqId !== reqIdRef.current) return;
          setProfile(data);
          setLoadError(null);
        })
        .catch((err: unknown) => {
          if (reqId !== reqIdRef.current) return;
          const status = err instanceof CustomerProfileApiError ? err.status : null;
          const message = err instanceof Error ? err.message : String(err);
          setProfile(null);
          setLoadError({ status, message });
        })
        .finally(() => {
          if (reqId === reqIdRef.current) {
            setLoading(false);
          }
        });
    },
    []
  );

  useEffect(() => {
    if (!isOpen || !normalizedCustomerId) {
      reqIdRef.current += 1;
      return;
    }
    void fetchProfile(workspaceId, normalizedCustomerId);
    return () => {
      reqIdRef.current += 1;
    };
  }, [isOpen, workspaceId, normalizedCustomerId, fetchProfile]);

  const handleRetry = useCallback(() => {
    if (!normalizedCustomerId) return;
    setLoading(true);
    setLoadError(null);
    void fetchProfile(workspaceId, normalizedCustomerId);
  }, [fetchProfile, workspaceId, normalizedCustomerId]);

  const handleConfirmDelete = async () => {
    if (!normalizedCustomerId || deleting) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      const result = await customerProfileService.deleteProfile(workspaceId, normalizedCustomerId);
      setDeleteResult(result);
      setProfile(null);
      setConfirmingDelete(false);
      onDeleted?.(result);
    } catch (err: unknown) {
      setDeleteError(err instanceof Error ? err.message : String(err));
    } finally {
      setDeleting(false);
    }
  };

  const attributeEntries = profile ? Object.entries(profile.attributes ?? {}) : [];

  return (
    <SlideDrawer
      isOpen={isOpen}
      onClose={onClose}
      title="Hồ sơ khách hàng"
      subtitle={normalizedCustomerId ? `Mã khách hàng: ${normalizedCustomerId}` : undefined}
      maxWidthClassName="max-w-xl"
      footer={
        <div className="flex items-center justify-end">
          <Button variant="outline" size="sm" onClick={onClose}>
            Đóng
          </Button>
        </div>
      }
    >
      <div className="space-y-5">
        {loading && <LoadingRow text="Đang tải hồ sơ khách hàng..." />}

        {!loading && deleteResult && (
          <div className="space-y-4">
            <Notice kind="success">{deleteResult.message}</Notice>
            <div className="rounded-xl border border-edgeHair bg-surface-subtle/60 p-4 text-xs text-ink-soft">
              Hồ sơ khách hàng{" "}
              <span className="font-mono font-medium text-ink">{deleteResult.customer_id}</span>{" "}
              không còn tồn tại trong bộ nhớ dài hạn của doanh nghiệp.
            </div>
          </div>
        )}

        {!loading && !deleteResult && loadError?.status === 404 && (
          <div className="rounded-xl border border-edgeHair bg-surface-subtle/50 p-6 text-center">
            <div className="mx-auto flex h-10 w-10 items-center justify-center rounded-full border border-edgeHair bg-surface text-ink-mute">
              <UserX className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
            </div>
            <h4 className="mt-3 text-sm font-semibold text-ink">
              Không tìm thấy hồ sơ hoặc đã hết hạn
            </h4>
            <p className="mt-1.5 text-xs leading-relaxed text-ink-soft">
              Không có hồ sơ lưu trữ cho{" "}
              <span className="font-mono font-medium text-ink">{normalizedCustomerId}</span>, hoặc
              hồ sơ đã tự động hết hạn theo chính sách lưu trữ của doanh nghiệp.
            </p>
            <div className="mt-4">
              <Button variant="outline" size="sm" onClick={handleRetry}>
                Kiểm tra lại
              </Button>
            </div>
          </div>
        )}

        {!loading && !deleteResult && loadError?.status === 403 && (
          <div className="space-y-3">
            <Notice kind="error">
              <span className="inline-flex items-start gap-1.5">
                <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={2} aria-hidden="true" />
                <span>{loadError.message}</span>
              </span>
            </Notice>
          </div>
        )}

        {!loading &&
          !deleteResult &&
          loadError &&
          loadError.status !== 404 &&
          loadError.status !== 403 && (
            <ErrorRetryState
              title="Không thể tải hồ sơ khách hàng"
              message={loadError.message}
              onRetry={handleRetry}
              retrying={loading}
            />
          )}

        {!loading && !deleteResult && profile && (
          <>
            {/* Basic identity & retention */}
            <section className="rounded-xl border border-edgeHair bg-surface-subtle/30 p-4">
              <div className="mb-2.5 flex items-center gap-2">
                <UserRound className="h-4 w-4 text-accent" strokeWidth={2} aria-hidden="true" />
                <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-soft">
                  Thông tin cơ bản
                </h4>
              </div>
              <dl className="divide-y divide-edgeHair/70">
                <DetailRow label="Họ và tên" value={profile.full_name || "Chưa có"} />
                <DetailRow label="Cách xưng hô" value={profile.salutation || "Chưa có"} />
                <DetailRow label="Mã khách hàng" value={profile.customer_id} mono />
                <DetailRow label="Thời hạn lưu trữ" value={`${profile.retention_days} ngày`} />
              </dl>
            </section>

            {/* Preferred services */}
            <section className="rounded-xl border border-edgeHair bg-surface p-4">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-soft">
                Dịch vụ ưa thích
              </h4>
              {profile.preferred_services.length > 0 ? (
                <div className="mt-2.5 flex flex-wrap gap-1.5">
                  {profile.preferred_services.map((service, index) => (
                    <span
                      key={`${service}-${index}`}
                      className="rounded-full border border-accent/20 bg-accent-soft/60 px-2.5 py-1 text-xs font-medium text-accent-ink"
                    >
                      {service}
                    </span>
                  ))}
                </div>
              ) : (
                <p className="mt-2 text-xs text-ink-mute">Chưa có dịch vụ ưa thích nào.</p>
              )}
            </section>

            {/* Ticket history */}
            <section className="rounded-xl border border-edgeHair bg-surface p-4">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-soft">
                Lịch sử ticket ({profile.ticket_history.length})
              </h4>
              {profile.ticket_history.length > 0 ? (
                <div className="mt-2.5 flex flex-wrap gap-1.5">
                  {profile.ticket_history.map((ticketId, index) => (
                    <span
                      key={`${ticketId}-${index}`}
                      className="rounded-md border border-edgeHair bg-surface-subtle px-2 py-0.5 font-mono text-xs font-medium text-ink tabular-nums"
                    >
                      {ticketId}
                    </span>
                  ))}
                </div>
              ) : (
                <p className="mt-2 text-xs text-ink-mute">Chưa có ticket liên kết.</p>
              )}
            </section>

            {/* Custom attributes */}
            <section className="rounded-xl border border-edgeHair bg-surface p-4">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-soft">
                Thuộc tính bổ sung
              </h4>
              {attributeEntries.length > 0 ? (
                <dl className="mt-2 divide-y divide-edgeHair/70">
                  {attributeEntries.map(([key, value]) => (
                    <DetailRow key={key} label={key} value={formatAttributeValue(value)} />
                  ))}
                </dl>
              ) : (
                <p className="mt-2 text-xs text-ink-mute">Chưa có thuộc tính bổ sung.</p>
              )}
            </section>

            {/* Timestamps */}
            <section className="rounded-xl border border-edgeHair bg-surface-subtle/30 p-4">
              <div className="mb-2 flex items-center gap-2">
                <Clock className="h-3.5 w-3.5 text-ink-mute" strokeWidth={2} aria-hidden="true" />
                <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-soft">
                  Mốc thời gian
                </h4>
              </div>
              <dl className="divide-y divide-edgeHair/70">
                <DetailRow label="Tạo lúc" value={formatDateTime(profile.created_at)} mono />
                <DetailRow label="Cập nhật lần cuối" value={formatDateTime(profile.updated_at)} mono />
                <DetailRow
                  label="Tương tác gần nhất"
                  value={formatDateTime(profile.last_interaction_at)}
                  mono
                />
              </dl>
            </section>

            {/* Two-step erasure confirmation */}
            <section className="rounded-xl border border-status-urgent/30 bg-status-urgent/[0.04] p-4">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <h4 className="text-xs font-semibold text-status-urgent">
                    Xóa hồ sơ khách hàng
                  </h4>
                  <p className="mt-1 text-xs leading-relaxed text-ink-soft">
                    Xóa vĩnh viễn bộ nhớ dài hạn của khách hàng này khỏi doanh nghiệp theo yêu cầu
                    quyền riêng tư. Thao tác này không thể hoàn tác.
                  </p>
                </div>
                {!confirmingDelete && (
                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => {
                      setDeleteError(null);
                      setConfirmingDelete(true);
                    }}
                    className="shrink-0"
                  >
                    <Trash2 className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                    Xóa hồ sơ
                  </Button>
                )}
              </div>

              {confirmingDelete && (
                <div
                  ref={confirmBoxRef}
                  role="region"
                  aria-label="Xác nhận xóa hồ sơ khách hàng"
                  className="mt-3 space-y-3 rounded-lg border border-status-urgent/35 bg-surface p-3.5"
                >
                  <div className="flex items-start gap-2 text-xs text-status-urgent">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={2} aria-hidden="true" />
                    <p className="leading-relaxed">
                      Bạn chắc chắn muốn xóa vĩnh viễn hồ sơ của{" "}
                      <strong className="font-mono">{profile.customer_id}</strong>? Toàn bộ thông
                      tin lưu trữ và thuộc tính cá nhân sẽ bị xóa ngay lập tức.
                    </p>
                  </div>

                  {deleteError && <Notice kind="error">{deleteError}</Notice>}

                  <div className="flex flex-wrap items-center justify-end gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={deleting}
                      onClick={() => {
                        setConfirmingDelete(false);
                        setDeleteError(null);
                      }}
                    >
                      Hủy
                    </Button>
                    <Button
                      variant="danger"
                      size="sm"
                      disabled={deleting}
                      onClick={() => void handleConfirmDelete()}
                    >
                      {deleting ? "Đang xóa..." : "Xác nhận xóa hồ sơ"}
                    </Button>
                  </div>
                </div>
              )}
            </section>
          </>
        )}
      </div>
    </SlideDrawer>
  );
}
