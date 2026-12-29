"use client";

import React, { useCallback, useEffect, useId, useState } from "react";
import {
  DependencyHealth,
  DependencyHealthStatus,
  LangfuseTelemetryStatus,
  MessengerQueueStatus,
  ReadinessResponse,
  SseDeliveryWorkerStatus,
} from "@/types/portalConfig";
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

interface WorkerAnomalies {
  hasAnomaly: boolean;
  sseIssues: string[];
  messengerIssues: string[];
  summary: string | null;
}

export function getWorkerAnomalies(readiness: ReadinessResponse | null): WorkerAnomalies {
  const sseIssues: string[] = [];
  const messengerIssues: string[] = [];

  const sse = readiness?.sse_delivery_worker;
  if (sse) {
    if (!sse.running) sseIssues.push("đã dừng");
    if (sse.errors > 0) sseIssues.push(`${formatNumber(sse.errors)} lỗi`);
    if (sse.dropped > 0) sseIssues.push(`${formatNumber(sse.dropped)} bị loại bỏ`);
  }

  const mq = readiness?.messenger_queue;
  if (mq) {
    if (!mq.running) messengerIssues.push("đã dừng");
    if (mq.dead_lettered > 0) messengerIssues.push(`${formatNumber(mq.dead_lettered)} dead-letter`);
    if (mq.dropped > 0) messengerIssues.push(`${formatNumber(mq.dropped)} bị loại bỏ`);
    if ((mq.failed ?? 0) > 0) messengerIssues.push(`${formatNumber(mq.failed ?? 0)} thất bại`);
  }

  const parts: string[] = [];
  if (sseIssues.length > 0) {
    parts.push(`SSE delivery worker: ${sseIssues.join(", ")}`);
  }
  if (messengerIssues.length > 0) {
    parts.push(`Hàng đợi Messenger: ${messengerIssues.join(", ")}`);
  }

  return {
    hasAnomaly: parts.length > 0,
    sseIssues,
    messengerIssues,
    summary: parts.length > 0 ? parts.join(" · ") : null,
  };
}

function getPillProps(state: ReadinessStatusState): {
  pillState: "ok" | "warn" | "fail" | "na";
  label: string;
} {
  if (state.unavailable) {
    return { pillState: "na", label: "Không kiểm tra được" };
  }
  if (!state.readiness) {
    return { pillState: "na", label: state.loading ? "Đang kiểm tra..." : "Chưa đo" };
  }
  if (state.readiness.status === "unhealthy") {
    return { pillState: "fail", label: "Hệ thống không sẵn sàng" };
  }
  if (state.readiness.status === "degraded") {
    return { pillState: "warn", label: "Hệ thống suy giảm" };
  }
  if (getWorkerAnomalies(state.readiness).hasAnomaly) {
    return { pillState: "warn", label: "Cảnh báo worker" };
  }
  if (!state.readiness.telemetry.enabled) {
    return { pillState: "ok", label: "Sẵn sàng · Telemetry tắt" };
  }
  return { pillState: "ok", label: "Sẵn sàng" };
}

function getDependencyEntries(readiness: ReadinessResponse | null): [string, DependencyHealth][] {
  if (!readiness?.dependencies) return [];
  return Object.entries(readiness.dependencies);
}

function getDependencyStatusPill(status: DependencyHealthStatus): {
  pillState: "ok" | "warn" | "fail";
  label: string;
} {
  if (status === "unhealthy") {
    return { pillState: "fail", label: "Không khả dụng" };
  }
  if (status === "degraded") {
    return { pillState: "warn", label: "Suy giảm" };
  }
  return { pillState: "ok", label: "Đạt" };
}

function formatLatencyMs(latencyMs: number | null): string | null {
  if (latencyMs === null || latencyMs === undefined || !Number.isFinite(latencyMs)) {
    return null;
  }
  return `${formatNumber(Math.round(latencyMs))} ms`;
}

function formatDependencyIssue(name: string, dep: DependencyHealth): string {
  const statusText = dep.status === "unhealthy" ? "không khả dụng" : "suy giảm";
  if (dep.error) {
    return `${name} (${statusText}: ${dep.error})`;
  }
  return `${name} (${statusText})`;
}

function isTelemetryDegraded(telemetry: LangfuseTelemetryStatus): boolean {
  return (
    telemetry.error_count > 0 ||
    Boolean(telemetry.last_error) ||
    (telemetry.enabled && telemetry.auth_verified === false)
  );
}

function formatAuthVerified(authVerified: boolean | null): string {
  if (authVerified === true) return "Đã xác thực";
  if (authVerified === false) return "Thất bại";
  return "Chưa kiểm tra";
}

function formatQueueMode(mode: string): string {
  if (mode === "valkey") return "Valkey";
  if (mode === "in_process") return "In-process";
  return mode;
}

function StatCell({
  label,
  value,
  tone = "default",
  tabular = true,
}: {
  label: string;
  value: string;
  tone?: "default" | "ok" | "warn";
  tabular?: boolean;
}) {
  const isWarn = tone === "warn";
  const valueClass =
    tone === "ok"
      ? "font-medium text-status-success"
      : isWarn
        ? "font-semibold text-status-high"
        : "font-medium text-ink";

  return (
    <div
      className={
        isWarn
          ? "flex flex-col rounded-md border border-status-high/35 bg-status-high/10 px-2 py-1"
          : "flex flex-col py-1"
      }
    >
      <dt className="text-[10px] leading-tight text-ink-mute">{label}</dt>
      <dd className={`${valueClass}${tabular ? " tabular-nums" : ""}`}>{value}</dd>
    </div>
  );
}

function SseWorkerDetailsSection({ worker }: { worker: SseDeliveryWorkerStatus }) {
  return (
    <div className="mt-2.5 border-t border-current/15 pt-2.5">
      <div className="text-[11px] font-semibold text-ink">SSE delivery worker</div>
      <dl className="mt-1.5 grid grid-cols-2 gap-x-4 gap-y-1.5 text-[11px] sm:grid-cols-4 lg:grid-cols-7">
        <StatCell
          label="Trạng thái"
          value={worker.running ? "Đang chạy" : "Đã dừng"}
          tone={worker.running ? "ok" : "warn"}
          tabular={false}
        />
        <StatCell label="Đang chờ" value={formatNumber(worker.pending)} />
        <StatCell label="Đã đưa vào hàng đợi" value={formatNumber(worker.enqueued)} />
        <StatCell label="Đã ghi" value={formatNumber(worker.flushed)} />
        <StatCell label="Số batch" value={formatNumber(worker.batches_flushed)} />
        <StatCell
          label="Bị loại bỏ"
          value={formatNumber(worker.dropped)}
          tone={worker.dropped > 0 ? "warn" : "default"}
        />
        <StatCell
          label="Số lỗi"
          value={formatNumber(worker.errors)}
          tone={worker.errors > 0 ? "warn" : "default"}
        />
      </dl>
    </div>
  );
}

function DependencyProbesSection({
  dependencies,
}: {
  dependencies: [string, DependencyHealth][];
}) {
  return (
    <div className="mt-2.5 border-t border-current/15 pt-2.5">
      <div className="text-[11px] font-semibold text-ink">Thành phần phụ thuộc</div>
      <div className="mt-1.5 grid grid-cols-1 gap-2 sm:grid-cols-2">
        {dependencies.map(([name, dep]) => {
          const pill = getDependencyStatusPill(dep.status);
          const latency = formatLatencyMs(dep.latency_ms);
          const errorTagClass =
            dep.status === "unhealthy"
              ? "border-status-urgent/25 bg-status-urgent/10 text-status-urgent"
              : dep.status === "degraded"
                ? "border-status-high/25 bg-status-high/10 text-status-high"
                : "border-edgeHair bg-surface-subtle text-ink-soft";

          return (
            <div
              key={name}
              className="flex items-center justify-between gap-2 rounded-md border border-edgeHair bg-surface px-2.5 py-1.5 text-[11px]"
            >
              <div className="flex min-w-0 items-center gap-2">
                <span className="truncate font-mono font-semibold text-ink">{name}</span>
                {dep.error && (
                  <code
                    className={`truncate rounded border px-1.5 py-0.5 font-mono text-[10px] ${errorTagClass}`}
                    title={dep.error}
                  >
                    {dep.error}
                  </code>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {latency !== null && (
                  <span className="tabular-nums text-ink-mute">{latency}</span>
                )}
                <StatusPill state={pill.pillState} label={pill.label} />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function MessengerQueueDetailsSection({ queue }: { queue: MessengerQueueStatus }) {
  const failedCount = queue.failed ?? 0;
  return (
    <div className="mt-2.5 border-t border-current/15 pt-2.5">
      <div className="text-[11px] font-semibold text-ink">Hàng đợi Messenger</div>
      <dl className="mt-1.5 grid grid-cols-2 gap-x-4 gap-y-1.5 text-[11px] sm:grid-cols-3 lg:grid-cols-9">
        <StatCell label="Chế độ" value={formatQueueMode(queue.mode)} tabular={false} />
        <StatCell
          label="Trạng thái"
          value={queue.running ? "Đang chạy" : "Đã dừng"}
          tone={queue.running ? "ok" : "warn"}
          tabular={false}
        />
        <StatCell label="Đang chờ" value={formatNumber(queue.pending)} />
        <StatCell label="Đã đưa vào hàng đợi" value={formatNumber(queue.enqueued)} />
        <StatCell label="Thành công" value={formatNumber(queue.succeeded)} />
        <StatCell label="Thử lại" value={formatNumber(queue.retried)} />
        <StatCell
          label="Dead-letter"
          value={formatNumber(queue.dead_lettered)}
          tone={queue.dead_lettered > 0 ? "warn" : "default"}
        />
        <StatCell
          label="Bị loại bỏ"
          value={formatNumber(queue.dropped)}
          tone={queue.dropped > 0 ? "warn" : "default"}
        />
        <StatCell
          label="Thất bại"
          value={formatNumber(failedCount)}
          tone={failedCount > 0 ? "warn" : "default"}
        />
      </dl>
    </div>
  );
}

function ReadinessDetailsGrid({ readiness }: { readiness: ReadinessResponse }) {
  const { telemetry, sse_delivery_worker: sseWorker, messenger_queue: messengerQueue } = readiness;
  const dependencyEntries = getDependencyEntries(readiness);
  return (
    <div>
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
      {dependencyEntries.length > 0 && <DependencyProbesSection dependencies={dependencyEntries} />}
      {sseWorker && <SseWorkerDetailsSection worker={sseWorker} />}
      {messengerQueue && <MessengerQueueDetailsSection queue={messengerQueue} />}
    </div>
  );
}

/** Compact clickable status pill for Panel `actions` headers. */
export function ReadinessStatusBadge({ status }: { status: ReadinessStatusState }) {
  if (!status.enabled) return null;
  const { pillState, label } = getPillProps(status);
  const workerAnomalies = getWorkerAnomalies(status.readiness);
  const summarySuffix = workerAnomalies.summary ? `. ${workerAnomalies.summary}` : "";
  const titlePrefix = workerAnomalies.summary ? `${workerAnomalies.summary} — ` : "";

  return (
    <button
      type="button"
      onClick={status.toggleExpanded}
      aria-expanded={status.expanded}
      aria-controls={status.detailsId}
      aria-label={`Trạng thái hệ thống: ${label}${summarySuffix}. Bấm để xem chi tiết readiness, telemetry và hàng đợi worker.`}
      title={`${titlePrefix}Bấm để xem chi tiết trạng thái sẵn sàng, Langfuse telemetry và hàng đợi worker`}
      className="cursor-pointer rounded-md bizcare-focus motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-85"
    >
      <StatusPill state={pillState} label={label} />
    </button>
  );
}

/**
 * Renders a warning Notice automatically when server status === "degraded" or when
 * background worker/queue anomalies exist, or an expandable diagnostic detail Notice
 * when the operator clicks the header pill.
 */
export function ReadinessStatusBanner({ status }: { status: ReadinessStatusState }) {
  if (!status.enabled) return null;

  const { readiness, unavailable, expanded, detailsId, closeExpanded } = status;
  const workerAnomalies = getWorkerAnomalies(readiness);
  const dependencyEntries = getDependencyEntries(readiness);

  if (readiness?.status === "unhealthy") {
    const unhealthyDeps = dependencyEntries.filter(([, dep]) => dep.status === "unhealthy");
    const summaryParts = unhealthyDeps.map(([name, dep]) => formatDependencyIssue(name, dep));
    if (workerAnomalies.summary) {
      summaryParts.push(workerAnomalies.summary);
    }

    return (
      <div id={detailsId} className="mb-4">
        <Notice kind="error">
          <div className="space-y-1">
            <div className="font-semibold">
              {unhealthyDeps.length > 0
                ? "Hệ thống chưa sẵn sàng (lỗi thành phần phụ thuộc)"
                : "Hệ thống chưa sẵn sàng"}
            </div>
            <div className="text-ink-soft tabular-nums">
              {summaryParts.length > 0
                ? summaryParts.join(" · ")
                : "Một hoặc nhiều thành phần cốt lõi đang không khả dụng."}
            </div>
            {expanded && <ReadinessDetailsGrid readiness={readiness} />}
          </div>
        </Notice>
      </div>
    );
  }

  if (readiness?.status === "degraded") {
    const { telemetry } = readiness;
    const degradedDeps = dependencyEntries.filter(
      ([, dep]) => dep.status === "degraded" || dep.status === "unhealthy"
    );
    const telemetryDegraded = isTelemetryDegraded(telemetry);
    const showTelemetryLine = telemetryDegraded || degradedDeps.length === 0;
    const degradedCause =
      telemetryDegraded && degradedDeps.length > 0
        ? "Langfuse telemetry và thành phần phụ thuộc"
        : degradedDeps.length > 0
          ? "thành phần phụ thuộc"
          : "Langfuse telemetry";

    return (
      <div id={detailsId} className="mb-4">
        <Notice kind="warning">
          <div className="space-y-1">
            <div className="font-semibold">
              Hệ thống đang ở trạng thái suy giảm ({degradedCause})
            </div>
            {degradedDeps.length > 0 && (
              <div className="text-ink-soft tabular-nums">
                {degradedDeps.map(([name, dep]) => formatDependencyIssue(name, dep)).join(" · ")}
              </div>
            )}
            {showTelemetryLine && (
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
            )}
            {workerAnomalies.summary && (
              <div className="text-ink-soft tabular-nums">
                Cảnh báo worker nền: {workerAnomalies.summary}
              </div>
            )}
            {expanded && <ReadinessDetailsGrid readiness={readiness} />}
          </div>
        </Notice>
      </div>
    );
  }

  if (readiness?.status === "ok" && workerAnomalies.hasAnomaly) {
    return (
      <div id={detailsId} className="mb-4">
        <Notice kind="warning" onClose={expanded ? closeExpanded : undefined}>
          <div className="space-y-1">
            <div className="font-semibold">Cảnh báo worker nền</div>
            {workerAnomalies.summary && (
              <div className="text-ink-soft tabular-nums">{workerAnomalies.summary}</div>
            )}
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
