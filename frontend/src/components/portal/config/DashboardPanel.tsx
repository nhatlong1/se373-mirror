"use client";
import { RefreshCw } from "lucide-react";

import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { SlideDrawer } from "@/components/ui/SlideDrawer";
import {
  REVIEW_VERDICT_LABELS,
  RUN_STATUS_LABELS,
  TRACE_FLAG_LABELS,
  USE_CASE_LABELS,
  getRunStatusLabel,
  getTraceFlagLabel,
  getUseCaseLabel,
} from "@/config/labels";
import { portalConfigService } from "@/services/portalConfigService";
import { DashboardData } from "@/types/portalConfig";
import { ReadinessStatusBadge, ReadinessStatusBanner, useReadinessStatus } from "./ReadinessStatusBadge";
import { LoadingRow, Notice, Panel, formatNumber, formatUsd } from "./shared";
import { cn } from "@/utils";

const RANGES = [7, 14, 30, 90];

/** Business-facing names for the classifier's intent slugs. */
const INTENT_LABELS: Record<string, string> = {
  general_inquiry: "Hỏi thông tin chung",
  faq: "Câu hỏi thường gặp",
  order_status: "Tra cứu đơn hàng",
  pricing: "Hỏi giá & sản phẩm",
  out_of_scope: "Ngoài phạm vi hỗ trợ",
  complaint: "Khiếu nại / phản ánh",
  booking: "Đặt lịch / đặt hàng",
  reschedule_cancel: "Đổi lịch / huỷ đơn",
};

const CHANNEL_LABELS: Record<string, string> = {
  widget: "Widget Web",
  messenger: "Facebook Messenger",
};
const CHANNEL_TONES: Record<string, string> = {
  widget: "bg-accent",
  messenger: "bg-status-info",
};

/** Traces emit both the imperative verb and the past tense; label both. */
const REVIEW_LABELS: Record<string, string> = {
  pending: "Chờ duyệt",
  approve: "Đã duyệt",
  approved: "Đã duyệt",
  edit: "Sửa rồi duyệt",
  edited: "Sửa rồi duyệt",
  reject: "Từ chối",
  rejected: "Từ chối",
};
const REVIEW_TONES: Record<string, string> = {
  approve: "bg-status-success",
  approved: "bg-status-success",
  edit: "bg-accent",
  edited: "bg-accent",
  pending: "bg-status-high",
  reject: "bg-status-urgent",
  rejected: "bg-status-urgent",
};

const TICKET_STATUS_ORDER = ["open", "in_progress", "waiting_customer", "resolved", "closed"] as const;
const TICKET_STATUS_LABELS: Record<string, string> = {
  open: "Mới",
  in_progress: "Đang xử lý",
  waiting_customer: "Chờ khách",
  resolved: "Đã giải quyết",
  closed: "Đã đóng",
};
const TICKET_STATUS_TONES: Record<string, string> = {
  open: "bg-status-info",
  in_progress: "bg-accent",
  waiting_customer: "bg-status-high",
  resolved: "bg-status-success",
  closed: "bg-status-neutral",
};

const PRIORITY_ORDER = ["urgent", "high", "normal", "low"] as const;
const PRIORITY_LABELS: Record<string, string> = {
  urgent: "Cấp thiết",
  high: "Cao",
  normal: "Bình thường",
  low: "Thấp",
};
const PRIORITY_BAR_TONES: Record<string, string> = {
  urgent: "bg-status-urgent",
  high: "bg-status-high",
  normal: "bg-accent",
  low: "bg-status-neutral",
};
const PRIORITY_CHIP_STYLES: Record<string, string> = {
  urgent: "border-status-urgent/30 bg-status-urgent/10 text-status-urgent",
  high: "border-status-high/30 bg-status-high/10 text-status-high",
  normal: "border-accent/30 bg-accent-soft text-accent-ink",
  low: "border-edgeHair bg-surface-subtle text-ink-soft",
};

const VERDICT_TONES: Record<string, string> = {
  approve: "bg-status-success",
  revise: "bg-status-high",
  block: "bg-status-urgent",
};

const HANDLER_LABELS: Record<string, string> = {
  uc01: "Trả lời trực tiếp",
  uc01_reply: "Trả lời trực tiếp",
  fast_reply: "Trả lời nhanh",
  uc02: "Hỏi đáp kho tri thức",
  uc03: "Tra cứu & tạo ticket",
  multi_intent: "Xử lý nhiều yêu cầu",
  staff_review: "Chuyển nhân viên duyệt",
  khác: "Khác",
};

const RUN_STATUS_ORDER = ["success", "pending_review", "flagged", "degraded", "error"] as const;
const RUN_STATUS_TONES: Record<string, string> = {
  success: "bg-status-success",
  pending_review: "bg-status-info",
  flagged: "bg-status-high",
  degraded: "bg-status-urgent/70",
  error: "bg-status-urgent",
};

const TRACE_FLAG_BAR_TONES: Record<string, string> = Object.fromEntries(
  Object.entries(TRACE_FLAG_LABELS).map(([key, meta]) => [
    key,
    meta.tone === "fail" ? "bg-status-urgent" : "bg-status-high",
  ])
);

/** Order a breakdown by a fixed lifecycle order, then append any unknown keys. */
function orderedEntries(
  data: Record<string, number>,
  order: readonly string[]
): [string, number][] {
  const keys = Object.keys(data);
  const known = order.filter((k) => keys.includes(k));
  const extra = keys.filter((k) => !order.includes(k)).sort();
  return [...known, ...extra].map((k) => [k, data[k] ?? 0]);
}

function pctOf(value: number, sum: number): number {
  return sum > 0 ? Math.round((value / sum) * 100) : 0;
}

/** One KPI card. Figure first, quiet context under it. */
function Metric({ label, value, sub }: { label: string; value: string; sub?: React.ReactNode }) {
  return (
    <div className="rounded-xl border border-edgeHair bg-surface px-5 py-4 shadow-card">
      <div className="text-xs font-medium text-ink-soft">{label}</div>
      <div className="mt-2 text-[28px] font-semibold leading-none tracking-tight text-ink tabular-nums">{value}</div>
      <div className="mt-2 min-h-[1rem] text-[11.5px] text-ink-mute tabular-nums">{sub ?? "\u00a0"}</div>
    </div>
  );
}

/**
 * Shared shell for the bottom summary cards. The whole card is clickable
 * (opens the drill-down drawer); the footer CTA is a real button so it is
 * keyboard reachable, and it stops propagation to avoid a double open.
 */
function InsightCard({
  title,
  totalText,
  metaText,
  ctaLabel,
  onOpen,
  className,
  children,
}: {
  title: string;
  totalText: string;
  metaText: React.ReactNode;
  ctaLabel: string;
  onOpen: () => void;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <section
      onClick={onOpen}
      className={cn(
        "group flex cursor-pointer flex-col justify-between rounded-xl border border-edgeHair bg-surface shadow-card [contain:layout_paint] motion-safe:transition-colors motion-safe:duration-150 hover:border-edgeStrong focus-within:ring-2 focus-within:ring-focus",
        className
      )}
    >
      <div className="flex items-center justify-between gap-2 border-b border-edgeHair px-4 py-3">
        <h3 className="text-[13px] font-semibold tracking-tight text-ink">{title}</h3>
        <span className="font-mono text-[11px] tabular-nums text-ink-mute">{totalText}</span>
      </div>
      <div className="flex-1 px-4 py-3.5">{children}</div>
      <div className="flex items-center justify-between gap-2 border-t border-edgeHair bg-surface-subtle/40 px-4 py-2.5">
        <span className="text-[11px] text-ink-mute tabular-nums">{metaText}</span>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onOpen();
          }}
          className="inline-flex cursor-pointer items-center gap-1 rounded text-xs font-semibold text-accent-ink motion-safe:transition-colors hover:text-accent-hover bizcare-focus"
        >
          {ctaLabel}
        </button>
      </div>
    </section>
  );
}

/** Micro-header for a sub-block inside a card or drawer. */
function MicroRow({ label, right }: { label: string; right?: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-[11px] font-medium text-ink-mute">{label}</span>
      {right !== undefined && (
        <span className="text-[11px] font-medium text-ink-mute tabular-nums">{right}</span>
      )}
    </div>
  );
}

/** Proportional, single-row stacked bar. Segments with value 0 are dropped. */
function StackedBar({
  segments,
  className,
}: {
  segments: { key: string; value: number; tone: string }[];
  className?: string;
}) {
  const sum = segments.reduce((s, seg) => s + seg.value, 0);
  const visible = segments.filter((seg) => seg.value > 0);
  if (sum <= 0 || visible.length === 0) {
    return <div className={cn("h-2.5 w-full overflow-hidden rounded-full bg-surface-subtle", className)} />;
  }
  return (
    <div className={cn("flex w-full gap-0.5 overflow-hidden rounded-full bg-surface-subtle", className)}>
      {visible.map((seg) => (
        <span
          key={seg.key}
          className={cn("h-full", seg.tone)}
          style={{ width: `${(seg.value / sum) * 100}%` }}
        />
      ))}
    </div>
  );
}

/**
 * Full bar list used inside the drill-down drawers: label, count, share and a
 * full-width bar scaled to the largest value (minimum visible sliver for > 0).
 */
function DetailBarList({
  title,
  entries,
  labels,
  formatLabel,
  tones,
  emptyText,
  right,
}: {
  title: string;
  entries: [string, number][];
  labels?: Record<string, string>;
  formatLabel?: (key: string) => string;
  tones?: Record<string, string>;
  emptyText: string;
  right?: React.ReactNode;
}) {
  const sum = entries.reduce((s, [, v]) => s + v, 0);
  const max = Math.max(1, ...entries.map(([, v]) => v));
  return (
    <div className="rounded-xl border border-edgeHair bg-surface p-4">
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-[13px] font-semibold tracking-tight text-ink">{title}</h4>
        {right !== undefined && (
          <span className="font-mono text-[11px] tabular-nums text-ink-mute">{right}</span>
        )}
      </div>
      {entries.length === 0 ? (
        <div className="mt-3 text-xs text-ink-mute">{emptyText}</div>
      ) : (
        <ul className="mt-3 space-y-3">
          {entries.map(([key, value]) => {
            const name = formatLabel ? formatLabel(key) : (labels?.[key] ?? key);
            const pct = pctOf(value, sum);
            return (
              <li key={key}>
                <div className="flex items-baseline justify-between gap-3 text-xs">
                  <span className="truncate font-medium text-ink-soft" title={name}>
                    {name}
                  </span>
                  <span className="shrink-0 tabular-nums">
                    <span className="font-semibold text-ink">{formatNumber(value)}</span>
                    <span className="ml-1.5 text-[11px] text-ink-mute">({pct}%)</span>
                  </span>
                </div>
                <div className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-surface-subtle">
                  <span
                    className={cn("block h-full rounded-full", tones?.[key] ?? "bg-accent")}
                    style={{ width: `${value > 0 ? Math.max(3, (value / max) * 100) : 0}%` }}
                  />
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

/** Two-up summary strip for the top of a drill-down drawer. */
function SummaryStrip({
  items,
}: {
  items: { label: string; value: string; valueClassName?: string }[];
}) {
  return (
    <div className="grid grid-cols-2 gap-3">
      {items.map((item) => (
        <div key={item.label} className="rounded-xl border border-edgeHair bg-surface-subtle/60 px-3.5 py-2.5">
          <div className="text-[11px] text-ink-mute">{item.label}</div>
          <div className={cn("mt-1 text-lg font-semibold tabular-nums text-ink", item.valueClassName)}>
            {item.value}
          </div>
        </div>
      ))}
    </div>
  );
}

/** Round `rawMax` up to a readable 4-step axis (1/2/2.5/5/10 × 10^n). */
function computeNiceScale(rawMax: number): { yMax: number; ticks: number[] } {
  if (rawMax <= 0) return { yMax: 4, ticks: [4, 3, 2, 1, 0] };
  const rawStep = rawMax / 4;
  const magnitude = Math.pow(10, Math.floor(Math.log10(rawStep)));
  const residual = rawStep / magnitude;
  const niceFactor =
    residual <= 1 ? 1 : residual <= 2 ? 2 : residual <= 2.5 ? 2.5 : residual <= 5 ? 5 : 10;
  const step = Math.max(1, Math.ceil(niceFactor * magnitude));
  return { yMax: step * 4, ticks: [step * 4, step * 3, step * 2, step, 0] };
}

/** "2026-01-05" → "05/01". */
function formatShortDate(dateStr: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateStr);
  if (!match) return dateStr;
  return `${match[3]}/${match[2]}`;
}

/**
 * Daily column chart with a readable Y axis, gridlines, a 2px baseline tick
 * for zero-run days and a hover tooltip pinned inside the plot area (so it is
 * never clipped by a card's paint containment or the viewport).
 */
export function DailyChart({ series }: { series: DashboardData["series"] }) {
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);
  const [focusedIndex, setFocusedIndex] = useState<number | null>(null);
  const [dismissed, setDismissed] = useState(false);
  const plotRef = useRef<HTMLDivElement>(null);
  const tooltipId = useId();

  const rawMax = series.reduce((m, d) => Math.max(m, d.runs), 0);
  const totalRuns = series.reduce((s, d) => s + d.runs, 0);
  const { yMax, ticks } = computeNiceScale(rawMax);
  const activeIndex = dismissed ? null : (hoveredIndex ?? focusedIndex);
  const active = activeIndex !== null ? (series[activeIndex] ?? null) : null;

  useEffect(() => {
    if (active === null) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setDismissed(true);
      }
    };
    const handlePointerDown = (event: PointerEvent) => {
      if (plotRef.current && !plotRef.current.contains(event.target as Node | null)) {
        setHoveredIndex(null);
        setFocusedIndex(null);
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    document.addEventListener("pointerdown", handlePointerDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.removeEventListener("pointerdown", handlePointerDown);
    };
  }, [active]);

  const xAxisIndices = useMemo(() => {
    const n = series.length;
    if (n <= 7) return series.map((_, i) => i);
    const picks = [0, Math.round((n - 1) * 0.25), Math.round((n - 1) * 0.5), Math.round((n - 1) * 0.75), n - 1];
    return Array.from(new Set(picks));
  }, [series]);

  return (
    <section className="rounded-xl border border-edgeHair bg-surface shadow-card">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-edgeHair px-5 py-3.5">
        <h3 className="text-[13.5px] font-semibold tracking-tight text-ink">Lượt trả lời theo ngày</h3>
        <div className="text-xs text-ink-mute tabular-nums">
          {rawMax === 0
            ? "Chưa có lượt trả lời"
            : `Tổng ${formatNumber(totalRuns)} lượt · Cao nhất ${formatNumber(rawMax)}/ngày`}
        </div>
      </div>

      <div className="px-5 pb-4 pt-5">
        {series.length === 0 ? (
          <div className="flex h-52 items-center justify-center text-xs text-ink-mute">
            Chưa có dữ liệu theo ngày.
          </div>
        ) : (
          <>
            <div className="flex gap-3">
              <div
                aria-hidden="true"
                className="flex h-52 w-10 shrink-0 select-none flex-col justify-between text-right font-mono text-[10.5px] leading-none text-ink-mute tabular-nums"
              >
                {ticks.map((tick) => (
                  <span key={tick}>{formatNumber(tick)}</span>
                ))}
              </div>

              <div
                ref={plotRef}
                className="relative h-52 flex-1"
                onMouseLeave={() => setHoveredIndex(null)}
              >
                {/* Gridlines: dashed quarter steps + solid baseline */}
                {[0, 25, 50, 75].map((top) => (
                  <div
                    key={top}
                    aria-hidden="true"
                    className="pointer-events-none absolute inset-x-0 border-t border-dashed border-edgeHair"
                    style={{ top: `${top}%` }}
                  />
                ))}
                <div
                  aria-hidden="true"
                  className="pointer-events-none absolute inset-x-0 bottom-0 border-t border-edgeStrong/80"
                />

                <div
                  className={cn(
                    "relative z-10 flex h-full items-end",
                    series.length <= 14 ? "gap-2" : series.length <= 31 ? "gap-1" : "gap-[2px]"
                  )}
                >
                  {series.map((d, i) => {
                    const isActive = activeIndex === i;
                    return (
                      <button
                        key={d.date}
                        type="button"
                        onMouseEnter={() => {
                          setHoveredIndex(i);
                          setDismissed(false);
                        }}
                        onFocus={() => {
                          setFocusedIndex(i);
                          setDismissed(false);
                        }}
                        onClick={() => {
                          setFocusedIndex(i);
                          setDismissed(false);
                        }}
                        onBlur={() => {
                          setFocusedIndex((prev) => (prev === i ? null : prev));
                        }}
                        aria-label={`${d.date}: ${d.runs} lượt, ${d.conversations} hội thoại, ${formatUsd(d.cost_usd)}`}
                        aria-describedby={isActive && active !== null ? tooltipId : undefined}
                        className="relative flex h-full flex-1 cursor-pointer flex-col items-center justify-end border-0 bg-transparent p-0 bizcare-focus-inset"
                      >
                        <span
                          aria-hidden="true"
                          className={cn(
                            "pointer-events-none absolute inset-0 rounded-t-md transition-colors duration-100",
                            isActive ? "bg-surface-subtle/80" : "bg-transparent"
                          )}
                        />
                        <span
                          aria-hidden="true"
                          className={cn(
                            "relative z-10 block w-full max-w-[36px] rounded-t-[4px] motion-safe:transition-colors motion-safe:duration-100",
                            d.runs > 0
                              ? isActive
                                ? "bg-accent"
                                : activeIndex !== null
                                  ? "bg-accent/45"
                                  : "bg-accent/85"
                              : isActive
                                ? "bg-edgeStrong"
                                : "bg-edgeHair"
                          )}
                          style={{
                            height: d.runs > 0 ? `${Math.max(3, (d.runs / yMax) * 100)}%` : "2px",
                            minHeight: d.runs > 0 ? "4px" : "2px",
                          }}
                        />
                      </button>
                    );
                  })}
                </div>

                {/* Floating tooltip, positioned inside the plot top so nothing clips it */}
                {active !== null && activeIndex !== null && (() => {
                  const pct = ((activeIndex + 0.5) / series.length) * 100;
                  const style: React.CSSProperties =
                    pct < 20
                      ? { left: 0 }
                      : pct > 80
                        ? { right: 0 }
                        : { left: `${pct}%`, transform: "translateX(-50%)" };
                  return (
                    <div
                      id={tooltipId}
                      role="tooltip"
                      className="absolute top-1 z-20 select-text whitespace-nowrap rounded-lg border border-edgeStrong bg-surface-elevated px-3 py-2 text-[11.5px] text-ink shadow-popover"
                      style={style}
                    >
                      <div className="font-semibold tabular-nums text-ink">{active.date}</div>
                      <div className="mt-1 flex items-center gap-3 text-ink-soft tabular-nums">
                        <span className="inline-flex items-center gap-1">
                          <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-accent" />
                          <strong className="font-semibold text-ink">{formatNumber(active.runs)}</strong> lượt
                        </span>
                        <span>{formatNumber(active.conversations)} hội thoại</span>
                        <span className="font-mono">{formatUsd(active.cost_usd)}</span>
                      </div>
                    </div>
                  );
                })()}
              </div>
            </div>

            <div className="ml-[3.25rem] mt-2.5 flex items-center justify-between font-mono text-[10.5px] text-ink-mute tabular-nums">
              {series.length <= 7 ? (
                series.map((d) => (
                  <span key={d.date} className="flex-1 text-center">
                    {formatShortDate(d.date)}
                  </span>
                ))
              ) : (
                xAxisIndices.map((idx) => <span key={idx}>{formatShortDate(series[idx].date)}</span>)
              )}
            </div>
          </>
        )}
      </div>
    </section>
  );
}

type DashboardDrawerView = "intents" | "channels" | "tickets" | "handlers" | "health";

export function DashboardPanel({ workspaceId }: { workspaceId: string }) {
  const [days, setDays] = useState(14);
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const fetchReadiness = useCallback(() => portalConfigService.getReadiness(), []);
  const readinessStatus = useReadinessStatus(fetchReadiness, reload);

  const [drawerView, setDrawerView] = useState<DashboardDrawerView | null>(null);
  const [lastDrawerView, setLastDrawerView] = useState<DashboardDrawerView>("intents");
  if (drawerView && drawerView !== lastDrawerView) {
    setLastDrawerView(drawerView);
  }
  const displayView = drawerView ?? lastDrawerView;

  const queryKey = `${workspaceId}:${days}:${reload}`;
  const [prevQueryKey, setPrevQueryKey] = useState(queryKey);
  if (prevQueryKey !== queryKey) {
    setPrevQueryKey(queryKey);
    setLoading(true);
    setError(null);
  }

  useEffect(() => {
    let cancelled = false;
    portalConfigService
      .getDashboard(workspaceId, days)
      .then((d) => !cancelled && setData(d))
      .catch((e: unknown) => !cancelled && setError(e instanceof Error ? e.message : String(e)))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [workspaceId, days, reload]);

  // --- Derived, memoised breakdowns (safe with `data === null`). ---
  const intentEntries = useMemo<[string, number][]>(
    () => (data ? Object.entries(data.by_intent).sort((a, b) => b[1] - a[1]) : []),
    [data]
  );
  const intentTotal = useMemo(
    () => intentEntries.reduce((s, [, v]) => s + v, 0),
    [intentEntries]
  );

  const channelEntries = useMemo<[string, number][]>(
    () => (data ? Object.entries(data.by_channel).sort((a, b) => b[1] - a[1]) : []),
    [data]
  );
  const channelTotal = useMemo(
    () => channelEntries.reduce((s, [, v]) => s + v, 0),
    [channelEntries]
  );

  const reviewEntries = useMemo<[string, number][]>(() => {
    if (!data) return [];
    const sr = data.staff_reviews ?? {};
    // Fold the imperative/past-tense pairs into one row each so the list is not doubled.
    const folded: Record<string, number> = {
      approve: (sr.approve ?? 0) + (sr.approved ?? 0),
      edit: (sr.edit ?? 0) + (sr.edited ?? 0),
      pending: sr.pending ?? data.totals.pending_reviews ?? 0,
      reject: (sr.reject ?? 0) + (sr.rejected ?? 0),
    };
    return Object.entries(folded).filter(([, v]) => v > 0);
  }, [data]);
  const reviewTotal = useMemo(
    () => reviewEntries.reduce((s, [, v]) => s + v, 0),
    [reviewEntries]
  );

  const verdictEntries = useMemo<[string, number][]>(
    () => (data ? Object.entries(data.uc08_verdicts ?? {}).sort((a, b) => b[1] - a[1]) : []),
    [data]
  );
  const verdictTotal = useMemo(
    () => verdictEntries.reduce((s, [, v]) => s + v, 0),
    [verdictEntries]
  );

  const ticketStatusEntries = useMemo<[string, number][]>(
    () => (data ? orderedEntries(data.tickets.by_status, TICKET_STATUS_ORDER) : []),
    [data]
  );
  const ticketPriorityEntries = useMemo<[string, number][]>(
    () => (data ? orderedEntries(data.tickets.by_priority, PRIORITY_ORDER) : []),
    [data]
  );

  const handlerEntries = useMemo<[string, number][]>(
    () => (data ? Object.entries(data.by_handler ?? {}).sort((a, b) => b[1] - a[1]) : []),
    [data]
  );
  const handlerTotal = useMemo(
    () => handlerEntries.reduce((s, [, v]) => s + v, 0),
    [handlerEntries]
  );

  const useCaseEntries = useMemo<[string, number][]>(
    () => (data ? Object.entries(data.by_use_case ?? {}).sort((a, b) => b[1] - a[1]) : []),
    [data]
  );
  const useCaseTotal = useMemo(
    () => useCaseEntries.reduce((s, [, v]) => s + v, 0),
    [useCaseEntries]
  );

  const statusEntries = useMemo<[string, number][]>(
    () =>
      data?.by_status
        ? orderedEntries(data.by_status, RUN_STATUS_ORDER).filter(([, v]) => v > 0)
        : [],
    [data]
  );
  const statusTotal = useMemo(
    () => statusEntries.reduce((s, [, v]) => s + v, 0),
    [statusEntries]
  );

  const flagEntries = useMemo<[string, number][]>(
    () =>
      data?.by_flag
        ? Object.entries(data.by_flag)
            .filter(([, v]) => v > 0)
            .sort((a, b) => b[1] - a[1])
        : [],
    [data]
  );
  const flagTotal = useMemo(
    () => flagEntries.reduce((s, [, v]) => s + v, 0),
    [flagEntries]
  );

  const activeTicketsCount = data
    ? (data.tickets.by_status.open ?? 0) +
      (data.tickets.by_status.in_progress ?? 0) +
      (data.tickets.by_status.waiting_customer ?? 0)
    : 0;

  const drawerTitle =
    displayView === "channels"
      ? "Chi tiết kênh hỗ trợ & Phản hồi"
      : displayView === "tickets"
      ? "Chi tiết tình trạng Ticket"
      : displayView === "handlers"
      ? "Chi tiết bộ xử lý & Chức năng"
      : displayView === "health"
      ? "Chi tiết sức khỏe lượt chạy"
      : "Chi tiết chủ đề khách hỏi";

  const t = data?.totals;
  const flaggedCount = t?.flagged ?? 0;
  const degradedCount = t?.degraded ?? 0;
  const apiUnavailableCount = t?.api_unavailable_tool_calls ?? 0;

  return (
    <div className="space-y-5">
      <Panel
        title="Thống kê vận hành"
        description="Tính từ trace của chính không gian này (mỗi tin nhắn của khách là một lượt) và kho ticket. Chi phí là ước tính theo bảng giá model."
        actions={
          <>
            <ReadinessStatusBadge status={readinessStatus} />
            <div
              className="inline-flex items-center rounded-lg border border-edgeHair bg-surface-subtle p-0.5 text-xs"
              role="group"
              aria-label="Khoảng thời gian"
            >
              {RANGES.map((r) => {
                const active = days === r;
                return (
                  <button
                    key={r}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setDays(r)}
                    className={
                      "cursor-pointer rounded-md px-2.5 py-1 font-medium tabular-nums motion-safe:transition-colors motion-safe:duration-150 bizcare-focus " +
                      (active ? "bg-surface text-ink shadow-lift" : "text-ink-mute hover:text-ink")
                    }
                  >
                    {r} ngày
                  </button>
                );
              })}
            </div>
            <Button variant="ghost" size="sm" onClick={() => setReload((x) => x + 1)} aria-label="Làm mới số liệu">
              <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
              Làm mới
            </Button>
          </>
        }
      >
        <ReadinessStatusBanner status={readinessStatus} />
        {loading && !data ? (
          <LoadingRow />
        ) : error ? (
          <Notice kind="error">{error}</Notice>
        ) : data && t ? (
          <div className="space-y-4">
            {/* KPI cards: four individual crisp cards. */}
            <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
              <Metric label="Lượt trả lời" value={formatNumber(t.runs)} sub={`${formatNumber(t.conversations)} hội thoại`} />
              <Metric
                label="Độ trễ trung bình"
                value={t.avg_latency_ms !== null ? `${(t.avg_latency_ms / 1000).toFixed(1)}s` : "—"}
                sub={t.p95_latency_ms !== null ? `p95 ${(t.p95_latency_ms / 1000).toFixed(1)}s` : "Chưa có dữ liệu"}
              />
              <Metric
                label="Lượng xử lý đã dùng"
                value={formatNumber(t.total_tokens)}
                sub={t.avg_tokens_per_run !== null ? `Trung bình ${formatNumber(t.avg_tokens_per_run)}/lượt` : "Chưa có dữ liệu"}
              />
              <Metric
                label="Chi phí ước tính"
                value={formatUsd(t.estimated_cost_usd)}
                sub={
                  <>
                    <span className={t.pending_reviews > 0 ? "font-medium text-status-high" : undefined}>
                      {formatNumber(t.pending_reviews)} chờ duyệt
                    </span>
                    {" · "}
                    <span className={t.errors > 0 ? "font-medium text-status-urgent" : undefined}>
                      {formatNumber(t.errors)} lỗi
                    </span>
                  </>
                }
              />
            </div>

            <DailyChart series={data.series} />

            {/* Balanced 2x2 insight cards → each opens a drill-down drawer. */}
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              {/* Card 1 — intents */}
              <InsightCard
                title="Chủ đề khách hỏi"
                totalText={`${formatNumber(intentTotal)} lượt`}
                metaText={
                  intentEntries.length > 0
                    ? `Hiển thị ${Math.min(4, intentEntries.length)}/${intentEntries.length} chủ đề`
                    : "0 chủ đề"
                }
                ctaLabel={
                  intentEntries.length > 0
                    ? `Xem tất cả (${intentEntries.length}) →`
                    : "Xem chi tiết →"
                }
                onOpen={() => setDrawerView("intents")}
              >
                {intentEntries.length === 0 ? (
                  <p className="text-xs text-ink-mute">Chưa có dữ liệu phân loại chủ đề.</p>
                ) : (
                  <ul className="space-y-2.5">
                    {intentEntries.slice(0, 4).map(([key, value]) => {
                      const pct = pctOf(value, intentTotal);
                      return (
                        <li key={key}>
                          <div className="flex items-baseline justify-between gap-3">
                            <span className="truncate text-xs font-medium text-ink-soft" title={INTENT_LABELS[key] ?? key}>
                              {INTENT_LABELS[key] ?? key}
                            </span>
                            <span className="shrink-0 tabular-nums">
                              <span className="font-semibold text-ink">{formatNumber(value)}</span>
                              <span className="ml-1.5 text-[11px] text-ink-mute">({pct}%)</span>
                            </span>
                          </div>
                          <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-surface-subtle">
                            <span
                              className="block h-full rounded-full bg-accent"
                              style={{ width: `${value > 0 ? Math.max(4, pct) : 0}%` }}
                            />
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </InsightCard>

              {/* Card 2 — channels & reviews */}
              <InsightCard
                title="Kênh hỗ trợ & Phản hồi"
                totalText={`${formatNumber(channelTotal)} lượt`}
                metaText={`${formatNumber(channelEntries.length)} kênh hoạt động`}
                ctaLabel="Xem chi tiết →"
                onOpen={() => setDrawerView("channels")}
              >
                <div className="space-y-3.5">
                  <div>
                    <MicroRow label="Phân bổ kênh" />
                    <StackedBar
                      className="mt-1.5 h-2.5"
                      segments={channelEntries.map(([key, value]) => ({
                        key,
                        value,
                        tone: CHANNEL_TONES[key] ?? "bg-status-neutral",
                      }))}
                    />
                    {channelTotal === 0 ? (
                      <p className="mt-2 text-xs text-ink-mute">Chưa có lượt hội thoại.</p>
                    ) : (
                      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                        {channelEntries.map(([key, value]) => (
                          <span key={key} className="inline-flex items-center gap-1.5 text-ink-soft">
                            <span
                              aria-hidden="true"
                              className={cn("h-2 w-2 rounded-full", CHANNEL_TONES[key] ?? "bg-status-neutral")}
                            />
                            <span>{CHANNEL_LABELS[key] ?? key}</span>
                            <span className="font-semibold text-ink tabular-nums">{pctOf(value, channelTotal)}%</span>
                            <span className="text-ink-mute tabular-nums">({formatNumber(value)})</span>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="border-t border-edgeHair pt-3">
                    <MicroRow
                      label="Nhân viên duyệt"
                      right={reviewTotal > 0 ? `${formatNumber(reviewTotal)} lượt` : "Tự động"}
                    />
                    <div className="mt-2 grid grid-cols-3 gap-2">
                      <div className="rounded-lg border border-edgeHair bg-surface-subtle/60 px-2.5 py-1.5">
                        <div className="text-sm font-semibold tabular-nums text-status-success">
                          {formatNumber((data.staff_reviews.approve ?? 0) + (data.staff_reviews.approved ?? 0) + (data.staff_reviews.edit ?? 0) + (data.staff_reviews.edited ?? 0))}
                        </div>
                        <div className="text-[10.5px] text-ink-mute">Đã duyệt</div>
                      </div>
                      <div className="rounded-lg border border-edgeHair bg-surface-subtle/60 px-2.5 py-1.5">
                        <div className="text-sm font-semibold tabular-nums text-status-high">
                          {formatNumber(data.staff_reviews.pending ?? t.pending_reviews ?? 0)}
                        </div>
                        <div className="text-[10.5px] text-ink-mute">Chờ duyệt</div>
                      </div>
                      <div className="rounded-lg border border-edgeHair bg-surface-subtle/60 px-2.5 py-1.5">
                        <div className="text-sm font-semibold tabular-nums text-status-urgent">
                          {formatNumber((data.staff_reviews.reject ?? 0) + (data.staff_reviews.rejected ?? 0))}
                        </div>
                        <div className="text-[10.5px] text-ink-mute">Từ chối</div>
                      </div>
                    </div>
                  </div>
                </div>
              </InsightCard>

              {/* Card 3 — tickets */}
              <InsightCard
                title="Tình trạng Ticket"
                totalText={`${formatNumber(data.tickets.total)} ticket`}
                metaText={`${formatNumber(activeTicketsCount)} đang mở`}
                ctaLabel="Xem chi tiết →"
                onOpen={() => setDrawerView("tickets")}
              >
                <div className="space-y-3.5">
                  <div>
                    <MicroRow label="Theo trạng thái" />
                    {data.tickets.total === 0 ? (
                      <p className="mt-2 text-xs text-ink-mute">Chưa có ticket nào.</p>
                    ) : (
                      <>
                        <StackedBar
                          className="mt-1.5 h-2.5"
                          segments={ticketStatusEntries.map(([key, value]) => ({
                            key,
                            value,
                            tone: TICKET_STATUS_TONES[key] ?? "bg-status-neutral",
                          }))}
                        />
                        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px]">
                          {ticketStatusEntries
                            .filter(([, value]) => value > 0)
                            .map(([key, value]) => (
                              <span key={key} className="inline-flex items-center gap-1.5 text-ink-soft">
                                <span
                                  aria-hidden="true"
                                  className={cn("h-2 w-2 rounded-full", TICKET_STATUS_TONES[key] ?? "bg-status-neutral")}
                                />
                                <span>{TICKET_STATUS_LABELS[key] ?? key}</span>
                                <span className="font-semibold text-ink tabular-nums">{formatNumber(value)}</span>
                              </span>
                            ))}
                        </div>
                      </>
                    )}
                  </div>

                  <div className="border-t border-edgeHair pt-3">
                    <MicroRow label="Theo mức ưu tiên" />
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {(["urgent", "high", "normal", "low"] as const)
                        .filter((p) => p !== "low" || (data.tickets.by_priority.low ?? 0) > 0)
                        .map((p) => (
                          <span
                            key={p}
                            className={cn(
                              "inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] font-medium tabular-nums",
                              PRIORITY_CHIP_STYLES[p]
                            )}
                          >
                            <span
                              aria-hidden="true"
                              className={cn("h-1.5 w-1.5 rounded-full", PRIORITY_BAR_TONES[p])}
                            />
                            {PRIORITY_LABELS[p]}
                            <span className="font-semibold">{formatNumber(data.tickets.by_priority[p] ?? 0)}</span>
                          </span>
                        ))}
                    </div>
                  </div>
                </div>
              </InsightCard>

              {/* Card 4 — handlers & use cases */}
              <InsightCard
                title="Bộ xử lý & Chức năng"
                totalText={`${formatNumber(handlerTotal)} lượt`}
                metaText={`${formatNumber(handlerEntries.length)} bộ xử lý · ${formatNumber(useCaseEntries.length)} chức năng`}
                ctaLabel="Xem chi tiết →"
                onOpen={() => setDrawerView("handlers")}
              >
                <div className="space-y-3.5">
                  <div>
                    <MicroRow label="Theo bộ xử lý" />
                    {handlerEntries.length === 0 ? (
                      <p className="mt-2 text-xs text-ink-mute">Chưa có dữ liệu bộ xử lý.</p>
                    ) : (
                      <ul className="mt-2 space-y-2">
                        {handlerEntries.slice(0, 3).map(([key, value]) => {
                          const label = HANDLER_LABELS[key] ?? key;
                          const pct = pctOf(value, handlerTotal);
                          return (
                            <li key={key}>
                              <div className="flex items-baseline justify-between gap-3">
                                <span className="truncate text-xs font-medium text-ink-soft" title={label}>
                                  {label}
                                </span>
                                <span className="shrink-0 tabular-nums">
                                  <span className="font-semibold text-ink">{formatNumber(value)}</span>
                                  <span className="ml-1.5 text-[11px] text-ink-mute">({pct}%)</span>
                                </span>
                              </div>
                              <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-surface-subtle">
                                <span
                                  className="block h-full rounded-full bg-accent"
                                  style={{ width: `${value > 0 ? Math.max(4, pct) : 0}%` }}
                                />
                              </div>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </div>

                  <div className="border-t border-edgeHair pt-3">
                    <MicroRow
                      label="Chức năng đã chạy"
                      right={useCaseTotal > 0 ? `${formatNumber(useCaseTotal)} lượt` : undefined}
                    />
                    {useCaseEntries.length === 0 ? (
                      <p className="mt-2 text-xs text-ink-mute">Chưa có dữ liệu chức năng.</p>
                    ) : (
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {useCaseEntries.slice(0, 4).map(([code, value]) => {
                          const label = getUseCaseLabel(code);
                          return (
                            <span
                              key={code}
                              className="inline-flex items-center gap-1.5 rounded-md border border-edgeHair bg-surface-subtle/60 px-2 py-1 text-[11px] font-medium text-ink-soft tabular-nums"
                            >
                              <span className="truncate max-w-[180px]" title={label}>
                                {label}
                              </span>
                              <span className="font-semibold text-ink">{formatNumber(value)}</span>
                            </span>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              </InsightCard>

              {/* Card 5 — run health (spans full width in 2-col grid) */}
              <InsightCard
                className="md:col-span-2"
                title="Sức khỏe lượt chạy"
                totalText={`${formatNumber(statusTotal)} lượt`}
                metaText={
                  <>
                    <span className={flaggedCount > 0 ? "font-medium text-status-high" : undefined}>
                      {formatNumber(flaggedCount)} cần kiểm tra
                    </span>
                    {" · "}
                    <span className={degradedCount > 0 ? "font-medium text-status-high" : undefined}>
                      {formatNumber(degradedCount)} suy giảm
                    </span>
                    {" · "}
                    <span className={apiUnavailableCount > 0 ? "font-medium text-status-urgent" : undefined}>
                      {formatNumber(apiUnavailableCount)} lỗi API doanh nghiệp
                    </span>
                  </>
                }
                ctaLabel={
                  flagEntries.length > 0
                    ? `Xem chi tiết (${flagEntries.length} cảnh báo) →`
                    : "Xem chi tiết →"
                }
                onOpen={() => setDrawerView("health")}
              >
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  {/* Left: status distribution + key health counters */}
                  <div className="space-y-3.5">
                    <div>
                      <MicroRow label="Phân bổ trạng thái" />
                      {statusTotal === 0 ? (
                        <p className="mt-2 text-xs text-ink-mute">Chưa có dữ liệu trạng thái lượt chạy.</p>
                      ) : (
                        <>
                          <StackedBar
                            className="mt-1.5 h-2.5"
                            segments={statusEntries.map(([key, value]) => ({
                              key,
                              value,
                              tone: RUN_STATUS_TONES[key] ?? "bg-status-neutral",
                            }))}
                          />
                          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px]">
                            {statusEntries.map(([key, value]) => (
                              <span key={key} className="inline-flex items-center gap-1.5 text-ink-soft">
                                <span
                                  aria-hidden="true"
                                  className={cn("h-2 w-2 rounded-full", RUN_STATUS_TONES[key] ?? "bg-status-neutral")}
                                />
                                <span>{getRunStatusLabel(key)}</span>
                                <span className="font-semibold text-ink tabular-nums">{pctOf(value, statusTotal)}%</span>
                                <span className="text-ink-mute tabular-nums">({formatNumber(value)})</span>
                              </span>
                            ))}
                          </div>
                        </>
                      )}
                    </div>

                    <div className="border-t border-edgeHair pt-3">
                      <MicroRow label="Chỉ số cần chú ý" />
                      <div className="mt-2 grid grid-cols-3 gap-2">
                        <div className="rounded-lg border border-edgeHair bg-surface-subtle/60 px-2.5 py-1.5">
                          <div
                            className={cn(
                              "text-sm font-semibold tabular-nums",
                              flaggedCount > 0 ? "text-status-high" : "text-ink"
                            )}
                          >
                            {formatNumber(flaggedCount)}
                          </div>
                          <div className="text-[10.5px] text-ink-mute">Cần kiểm tra</div>
                        </div>
                        <div className="rounded-lg border border-edgeHair bg-surface-subtle/60 px-2.5 py-1.5">
                          <div
                            className={cn(
                              "text-sm font-semibold tabular-nums",
                              degradedCount > 0 ? "text-status-high" : "text-ink"
                            )}
                          >
                            {formatNumber(degradedCount)}
                          </div>
                          <div className="text-[10.5px] text-ink-mute">Suy giảm</div>
                        </div>
                        <div className="rounded-lg border border-edgeHair bg-surface-subtle/60 px-2.5 py-1.5">
                          <div
                            className={cn(
                              "text-sm font-semibold tabular-nums",
                              apiUnavailableCount > 0 ? "text-status-urgent" : "text-ink"
                            )}
                          >
                            {formatNumber(apiUnavailableCount)}
                          </div>
                          <div className="text-[10.5px] text-ink-mute">Lỗi API doanh nghiệp</div>
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Right: top trace flags */}
                  <div className="border-t border-edgeHair pt-3 md:border-l md:border-t-0 md:pl-4 md:pt-0">
                    <MicroRow
                      label="Cảnh báo thường gặp"
                      right={flagTotal > 0 ? `${formatNumber(flagTotal)} lượt gắn cờ` : undefined}
                    />
                    {flagEntries.length === 0 ? (
                      <p className="mt-2 text-xs text-ink-mute">Không có cảnh báo bất thường.</p>
                    ) : (
                      <ul className="mt-2 space-y-2">
                        {flagEntries.slice(0, 4).map(([key, value]) => {
                          const label = getTraceFlagLabel(key);
                          const pct = pctOf(value, flagTotal);
                          return (
                            <li key={key}>
                              <div className="flex items-baseline justify-between gap-3">
                                <span className="truncate text-xs font-medium text-ink-soft" title={label}>
                                  {label}
                                </span>
                                <span className="shrink-0 tabular-nums">
                                  <span className="font-semibold text-ink">{formatNumber(value)}</span>
                                  <span className="ml-1.5 text-[11px] text-ink-mute">({pct}%)</span>
                                </span>
                              </div>
                              <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-surface-subtle">
                                <span
                                  className={cn("block h-full rounded-full", TRACE_FLAG_BAR_TONES[key] ?? "bg-status-high")}
                                  style={{ width: `${value > 0 ? Math.max(4, pct) : 0}%` }}
                                />
                              </div>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </div>
                </div>
              </InsightCard>
            </div>
          </div>
        ) : null}
      </Panel>

      {/* Drill-down drawer: one reusable slide-over, keyed by the last view so
          the content survives the 240ms exit slide. */}
      <SlideDrawer
        isOpen={drawerView !== null && Boolean(data)}
        onClose={() => setDrawerView(null)}
        title={drawerTitle}
        subtitle={`Khoảng thời gian: ${days} ngày gần nhất`}
        ariaLabel={drawerTitle}
        maxWidthClassName="max-w-lg"
        bodyClassName="space-y-5"
      >
        {displayView === "intents" && (
          <>
            <SummaryStrip
              items={[
                { label: "Tổng lượt phân loại", value: formatNumber(intentTotal) },
                { label: "Số nhóm chủ đề", value: formatNumber(intentEntries.length) },
              ]}
            />
            <DetailBarList
              title="Tất cả chủ đề khách hỏi"
              entries={intentEntries}
              labels={INTENT_LABELS}
              emptyText="Chưa có dữ liệu phân loại chủ đề."
              right={`${formatNumber(intentTotal)} lượt`}
            />
          </>
        )}

        {displayView === "channels" && (
          <>
            <div>
              <MicroRow label="Phân bổ kênh" right={`${formatNumber(channelTotal)} lượt`} />
              <StackedBar
                className="mt-1.5 h-2.5"
                segments={channelEntries.map(([key, value]) => ({
                  key,
                  value,
                  tone: CHANNEL_TONES[key] ?? "bg-status-neutral",
                }))}
              />
            </div>
            <DetailBarList
              title="Kênh hỗ trợ"
              entries={channelEntries}
              labels={CHANNEL_LABELS}
              tones={CHANNEL_TONES}
              emptyText="Chưa có lượt hội thoại nào theo kênh."
              right={`${formatNumber(channelTotal)} lượt`}
            />
            <DetailBarList
              title="Nhân viên duyệt"
              entries={reviewEntries}
              labels={REVIEW_LABELS}
              tones={REVIEW_TONES}
              emptyText="Chưa có lượt duyệt nào bởi nhân viên."
              right={reviewTotal > 0 ? `${formatNumber(reviewTotal)} lượt` : "Tự động"}
            />
            {reviewTotal === 0 && (t?.pending_reviews ?? 0) === 0 && (
              <p className="rounded-lg border border-edgeHair bg-surface-subtle/60 px-3.5 py-2.5 text-[11px] text-ink-soft">
                Mọi câu trả lời đều được hệ thống tự động gửi đi; chưa có lần duyệt tay nào.
              </p>
            )}
            {(data?.totals.pending_reviews ?? 0) > 0 && (
              <div className="rounded-lg border border-status-high/30 bg-status-high/10 px-3.5 py-2.5 text-xs text-status-high">
                <span className="font-semibold">{formatNumber(data?.totals.pending_reviews ?? 0)}</span> phản hồi đang chờ duyệt.
              </div>
            )}
            {verdictEntries.length > 0 && (
              <DetailBarList
                title="Kiểm duyệt tự động bằng AI"
                entries={verdictEntries}
                labels={REVIEW_VERDICT_LABELS}
                tones={VERDICT_TONES}
                emptyText="Chưa có kết quả kiểm duyệt tự động."
                right={`${formatNumber(verdictTotal)} lượt`}
              />
            )}
          </>
        )}

        {displayView === "tickets" && (
          <>
            <SummaryStrip
              items={[
                { label: "Tổng số ticket", value: formatNumber(data?.tickets.total ?? 0) },
                { label: "Đang xử lý / chờ", value: formatNumber(activeTicketsCount) },
              ]}
            />
            <DetailBarList
              title="Theo trạng thái"
              entries={ticketStatusEntries}
              labels={TICKET_STATUS_LABELS}
              tones={TICKET_STATUS_TONES}
              emptyText="Chưa có ticket nào."
              right={`${formatNumber(data?.tickets.total ?? 0)} ticket`}
            />
            <DetailBarList
              title="Theo mức ưu tiên"
              entries={ticketPriorityEntries}
              labels={PRIORITY_LABELS}
              tones={PRIORITY_BAR_TONES}
              emptyText="Chưa có ticket nào."
            />
          </>
        )}

        {displayView === "handlers" && (
          <>
            <SummaryStrip
              items={[
                { label: "Tổng lượt bộ xử lý", value: formatNumber(handlerTotal) },
                { label: "Tổng lượt chức năng", value: formatNumber(useCaseTotal) },
              ]}
            />
            <DetailBarList
              title="Theo bộ xử lý"
              entries={handlerEntries}
              labels={HANDLER_LABELS}
              emptyText="Chưa có dữ liệu bộ xử lý."
              right={`${formatNumber(handlerTotal)} lượt`}
            />
            <DetailBarList
              title="Theo chức năng"
              entries={useCaseEntries}
              labels={USE_CASE_LABELS}
              formatLabel={getUseCaseLabel}
              emptyText="Chưa có dữ liệu chức năng."
              right={`${formatNumber(useCaseTotal)} lượt`}
            />
          </>
        )}

        {displayView === "health" && (
          <>
            <SummaryStrip
              items={[
                {
                  label: "Cần kiểm tra",
                  value: formatNumber(flaggedCount),
                  valueClassName: flaggedCount > 0 ? "text-status-high" : undefined,
                },
                {
                  label: "Suy giảm",
                  value: formatNumber(degradedCount),
                  valueClassName: degradedCount > 0 ? "text-status-high" : undefined,
                },
                {
                  label: "Lỗi",
                  value: formatNumber(t?.errors ?? 0),
                  valueClassName: (t?.errors ?? 0) > 0 ? "text-status-urgent" : undefined,
                },
                {
                  label: "Lỗi API doanh nghiệp",
                  value: formatNumber(apiUnavailableCount),
                  valueClassName: apiUnavailableCount > 0 ? "text-status-urgent" : undefined,
                },
              ]}
            />
            {apiUnavailableCount > 0 && (
              <div
                role="alert"
                className="rounded-lg border border-status-urgent/30 bg-status-urgent/10 px-3.5 py-2.5 text-xs text-status-urgent"
              >
                Có <span className="font-semibold tabular-nums">{formatNumber(apiUnavailableCount)}</span> lượt gọi công cụ gặp lỗi không kết nối được API doanh nghiệp.
              </div>
            )}
            <DetailBarList
              title="Theo trạng thái lượt chạy"
              entries={statusEntries}
              labels={RUN_STATUS_LABELS}
              formatLabel={getRunStatusLabel}
              tones={RUN_STATUS_TONES}
              emptyText="Chưa có dữ liệu trạng thái lượt chạy."
              right={`${formatNumber(statusTotal)} lượt`}
            />
            <DetailBarList
              title="Theo cảnh báo phát sinh"
              entries={flagEntries}
              formatLabel={getTraceFlagLabel}
              tones={TRACE_FLAG_BAR_TONES}
              emptyText="Không có cảnh báo bất thường."
              right={`${formatNumber(flagTotal)} lượt`}
            />
          </>
        )}
      </SlideDrawer>
    </div>
  );
}
