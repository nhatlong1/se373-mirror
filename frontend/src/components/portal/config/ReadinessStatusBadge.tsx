"use client";

import React, { useCallback, useEffect, useId, useState } from "react";
import { ReadinessResponse } from "@/types/portalConfig";
import { Notice, StatusPill, formatDateTime, formatNumber } from "./shared";

export interface ReadinessStatusState {
  enabled: boolean;
  readiness: ReadinessResponse | null;
  loading: boolean;
  unavailable: boolean;
  expanded: boolean;
  detailsId: string;
  toggleExpanded: () => void;
  closeExpanded: () => void;
}

/**
 * Fetches GET /health/ready without blocking the parent panel.
 * If fetchReadiness is omitted (e.g. legacy TraceExplorerClient), returns enabled: false and performs no fetch.
 */
export function useReadinessStatus(
  fetchReadiness: (() => Promise<ReadinessResponse>) | undefined,
  reloadKey = 0
): ReadinessStatusState {
  const detailsId = useId();
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [loading, setLoading] = useState(Boolean(fetchReadiness));
  const [unavailable, setUnavailable] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const enabled = Boolean(fetchReadiness);

  useEffect(() => {
    if (!fetchReadiness) return;
    let cancelled = false;
    fetchReadiness()
      .then((res) => {
        if (cancelled) return;
        setReadiness(res);
        setUnavailable(false);
      })
      .catch(() => {
        if (cancelled) return;
        setReadiness(null);
        setUnavailable(true);
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [fetchReadiness, reloadKey]);

  const toggleExpanded = useCallback(() => {
    setExpanded((prev) => !prev);
  }, []);

  const closeExpanded = useCallback(() => {
    setExpanded(false);
  }, []);

  return {
    enabled,
    readiness,
    loading,
    unavailable,
    expanded,
    detailsId,
    toggleExpanded,
    closeExpanded,
  };
}

function getPillProps(state: ReadinessStatusState): {
  pillState: "ok" | "warn" | "na";
  label: string;
} {
  if (state.unavailable) {
    return { pillState: "na", label: "Không kiểm tra được" };
  }
  if (!state.readiness) {
    return { pillState: "na", label: state.loading ? "Đang kiểm tra..." : "Chưa đo" };
  }
  if (state.readiness.status === "degraded") {
    return { pillState: "warn", label: "Hệ thống suy giảm" };
  }
  if (!state.readiness.telemetry.enabled) {
    return { pillState: "ok", label: "Sẵn sàng · Telemetry tắt" };
  }
  return { pillState: "ok", label: "Sẵn sàng" };
}

function formatAuthVerified(authVerified: boolean | null): string {
  if (authVerified === true) return "Đã xác thực";
  if (authVerified === false) return "Thất bại";
  return "Chưa kiểm tra";
}

function ReadinessDetailsGrid({ readiness }: { readiness: ReadinessResponse }) {
  const { telemetry } = readiness;
  return (
    <dl className="mt-2 grid grid-cols-1 gap-x-4 gap-y-1.5 border-t border-current/15 pt-2 text-[11px] sm:grid-cols-2 lg:grid-cols-3">
      <div className="flex items-baseline gap-1.5">
        <dt className="text-ink-mute">Phiên bản:</dt>
        <dd className="font-mono font-medium text-ink">{readiness.version}</dd>
      </div>
      <div className="flex items-baseline gap-1.5">
        <dt className="text-ink-mute">Cập nhật lúc:</dt>
        <dd className="font-medium tabular-nums text-ink">{formatDateTime(readiness.timestamp)}</dd>
      </div>
      <div className="flex items-baseline gap-1.5">
        <dt className="text-ink-mute">Langfuse telemetry:</dt>
        <dd className="font-medium text-ink">{telemetry.enabled ? "Đang bật" : "Đã tắt"}</dd>
      </div>
      <div className="flex items-baseline gap-1.5">
        <dt className="text-ink-mute">Xác thực Langfuse:</dt>
        <dd className="font-medium text-ink">{formatAuthVerified(telemetry.auth_verified)}</dd>
      </div>
      <div className="flex items-baseline gap-1.5">
        <dt className="text-ink-mute">Số lỗi telemetry:</dt>
        <dd className="font-medium tabular-nums text-ink">{formatNumber(telemetry.error_count)}</dd>
      </div>
      <div className="flex items-baseline gap-1.5 sm:col-span-2 lg:col-span-1">
        <dt className="text-ink-mute shrink-0">Lỗi gần nhất:</dt>
        <dd className="truncate font-mono font-medium text-ink" title={telemetry.last_error ?? undefined}>
          {telemetry.last_error ?? "Không có"}
        </dd>
      </div>
    </dl>
  );
}

/** Compact clickable status pill for Panel `actions` headers. */
export function ReadinessStatusBadge({ status }: { status: ReadinessStatusState }) {
  if (!status.enabled) return null;
  const { pillState, label } = getPillProps(status);

  return (
    <button
      type="button"
      onClick={status.toggleExpanded}
      aria-expanded={status.expanded}
      aria-controls={status.detailsId}
      aria-label={`Trạng thái hệ thống: ${label}. Bấm để xem chi tiết readiness và telemetry.`}
      title="Bấm để xem chi tiết trạng thái sẵn sàng và Langfuse telemetry"
      className="cursor-pointer rounded-md bizcare-focus motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-85"
    >
      <StatusPill state={pillState} label={label} />
    </button>
  );
}

/**
 * Renders a degraded warning Notice automatically when server status === "degraded",
 * or an expandable diagnostic detail Notice when the operator clicks the header pill.
 */
export function ReadinessStatusBanner({ status }: { status: ReadinessStatusState }) {
  if (!status.enabled) return null;

  const { readiness, unavailable, expanded, detailsId, closeExpanded } = status;

  if (readiness?.status === "degraded") {
    const { telemetry } = readiness;
    return (
      <div id={detailsId} className="mb-4">
        <Notice kind="warning">
          <div className="space-y-1">
            <div className="font-semibold">
              Hệ thống đang ở trạng thái suy giảm (Langfuse telemetry)
            </div>
            <div className="text-ink-soft">
              <span>
                Số lỗi telemetry:{" "}
                <strong className="font-semibold tabular-nums text-ink">
                  {formatNumber(telemetry.error_count)}
                </strong>
              </span>
              {telemetry.last_error && (
                <>
                  {" · "}
                  <span>
                    Lỗi gần nhất:{" "}
                    <code className="rounded bg-surface/70 px-1 py-0.5 font-mono text-[11px] text-ink">
                      {telemetry.last_error}
                    </code>
                  </span>
                </>
              )}
              {telemetry.enabled && telemetry.auth_verified === false && (
                <>
                  {" · "}
                  <span>Xác thực Langfuse thất bại</span>
                </>
              )}
            </div>
            {expanded && <ReadinessDetailsGrid readiness={readiness} />}
          </div>
        </Notice>
      </div>
    );
  }

  if (!expanded) return null;

  if (unavailable) {
    return (
      <div id={detailsId} className="mb-4">
        <Notice kind="info" onClose={closeExpanded}>
          Không thể tải trạng thái sẵn sàng từ <code className="font-mono text-[11px]">/health/ready</code>.
          Dữ liệu thống kê và trace vẫn hoạt động bình thường.
        </Notice>
      </div>
    );
  }

  if (!readiness) {
    return (
      <div id={detailsId} className="mb-4">
        <Notice kind="info" onClose={closeExpanded}>
          Đang kiểm tra trạng thái sẵn sàng của hệ thống...
        </Notice>
      </div>
    );
  }

  return (
    <div id={detailsId} className="mb-4">
      <Notice kind="info" onClose={closeExpanded}>
        <div className="space-y-1">
          <div className="font-semibold text-ink">
            {readiness.telemetry.enabled
              ? "Hệ thống sẵn sàng · Langfuse telemetry đang hoạt động"
              : "Hệ thống sẵn sàng · Langfuse telemetry đang tắt"}
          </div>
          <ReadinessDetailsGrid readiness={readiness} />
        </div>
      </Notice>
    </div>
  );
}
