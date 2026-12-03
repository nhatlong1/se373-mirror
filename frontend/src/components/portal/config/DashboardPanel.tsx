"use client";

import React, { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { portalConfigService } from "@/services/portalConfigService";
import { DashboardData } from "@/types/portalConfig";
import { EvalDashboard } from "./EvalDashboard";
import { LoadingRow, Notice, Panel, formatNumber, formatUsd } from "./shared";

const RANGES = [7, 14, 30, 90];

const HANDLER_LABELS: Record<string, string> = {
  uc01: "UC-01 trả lời trực tiếp",
  uc02: "UC-02 FAQ có trích dẫn",
  uc03: "UC-03/04 tra cứu, ticket",
  staff_review: "Nhân viên duyệt",
};
const VERDICT_LABELS: Record<string, string> = { approve: "Cho gửi", revise: "Yêu cầu sửa", block: "Chặn" };
const STATUS_LABELS: Record<string, string> = {
  open: "Mới",
  in_progress: "Đang xử lý",
  waiting_customer: "Chờ khách",
  resolved: "Đã giải quyết",
  closed: "Đã đóng",
  pending: "Chờ duyệt",
  approve: "Đã duyệt",
  edit: "Sửa rồi duyệt",
  reject: "Từ chối",
};

function StatTile({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4">
      <div className="text-[11px] font-semibold text-zinc-500 uppercase tracking-wide">{label}</div>
      <div className="text-2xl font-bold mt-1 tabular-nums">{value}</div>
      {sub && <div className="text-[11px] text-zinc-500 mt-0.5">{sub}</div>}
    </div>
  );
}

/** Single-series horizontal bars: one hue, value as text beside the bar (never colour alone). */
function BarList({ title, data, labels }: { title: string; data: Record<string, number>; labels?: Record<string, string> }) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const max = Math.max(1, ...entries.map(([, v]) => v));
  return (
    <div className="rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4">
      <div className="text-xs font-bold mb-3">{title}</div>
      {entries.length === 0 ? (
        <div className="text-xs text-zinc-500">Chưa có dữ liệu.</div>
      ) : (
        <ul className="space-y-2">
          {entries.map(([key, value]) => (
            <li key={key} className="grid grid-cols-[minmax(0,9rem)_1fr_3rem] items-center gap-2 text-xs" title={`${labels?.[key] ?? key}: ${value}`}>
              <span className="truncate text-zinc-600 dark:text-zinc-400">{labels?.[key] ?? key}</span>
              <span className="h-2.5 rounded-full bg-zinc-100 dark:bg-zinc-800 overflow-hidden">
                <span className="block h-full rounded-full bg-blue-600 dark:bg-blue-500" style={{ width: `${(value / max) * 100}%` }} />
              </span>
              <span className="text-right tabular-nums font-semibold">{formatNumber(value)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function DailyChart({ series }: { series: DashboardData["series"] }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...series.map((d) => d.runs));
  const active = hover !== null ? series[hover] : null;
  return (
    <div className="rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4">
      <div className="flex items-baseline justify-between mb-3">
        <div className="text-xs font-bold">Lượt trả lời theo ngày</div>
        <div className="text-[11px] text-zinc-500 tabular-nums min-h-[1rem]">
          {active
            ? `${active.date}: ${active.runs} lượt · ${active.conversations} hội thoại · ${formatUsd(active.cost_usd)}`
            : `Cao nhất ${max} lượt/ngày`}
        </div>
      </div>
      <div className="relative h-36 flex items-end gap-[2px] border-b border-zinc-200 dark:border-zinc-800" onMouseLeave={() => setHover(null)}>
        <div className="absolute inset-x-0 top-0 border-t border-dashed border-zinc-200 dark:border-zinc-800" aria-hidden />
        {series.map((d, i) => (
          <div
            key={d.date}
            className="flex-1 h-full flex items-end cursor-default"
            onMouseEnter={() => setHover(i)}
            title={`${d.date}: ${d.runs} lượt`}
          >
            <div
              className={`w-full rounded-t ${hover === i ? "bg-blue-700 dark:bg-blue-400" : "bg-blue-600 dark:bg-blue-500"}`}
              style={{ height: d.runs ? `${Math.max(3, (d.runs / max) * 100)}%` : "0" }}
            />
          </div>
        ))}
      </div>
      <div className="flex justify-between text-[10px] text-zinc-500 mt-1 tabular-nums">
        <span>{series[0]?.date}</span>
        <span>{series[series.length - 1]?.date}</span>
      </div>
    </div>
  );
}

export function DashboardPanel({ workspaceId }: { workspaceId: string }) {
  const [days, setDays] = useState(14);
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    portalConfigService
      .getDashboard(workspaceId, days)
      .then((d) => !cancelled && setData(d))
      .catch((e: unknown) => !cancelled && setError(e instanceof Error ? e.message : String(e)))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [workspaceId, days, reload]);

  const t = data?.totals;
  return (
    <div className="space-y-5">
      <Panel
        code="S10"
        title="Dashboard thống kê"
        description="Tính từ trace của chính workspace này (mỗi tin nhắn khách = một lượt) và kho ticket. Chi phí là ước tính theo bảng giá model."
        actions={
          <>
            <div className="flex rounded-xl border border-zinc-300 dark:border-zinc-700 overflow-hidden text-xs" role="group" aria-label="Khoảng thời gian">
              {RANGES.map((r) => (
                <button
                  key={r}
                  onClick={() => setDays(r)}
                  className={`px-3 py-1.5 font-semibold ${days === r ? "bg-blue-600 text-white" : "hover:bg-zinc-100 dark:hover:bg-zinc-800"}`}
                >
                  {r} ngày
                </button>
              ))}
            </div>
            <Button variant="ghost" size="sm" onClick={() => setReload((x) => x + 1)}>
              ↻ Làm mới
            </Button>
          </>
        }
      >
        {loading && !data ? (
          <LoadingRow />
        ) : error ? (
          <Notice kind="error">{error}</Notice>
        ) : data && t ? (
          <div className="space-y-4">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <StatTile label="Lượt trả lời" value={formatNumber(t.runs)} sub={`${formatNumber(t.conversations)} hội thoại`} />
              <StatTile
                label="Độ trễ trung bình"
                value={t.avg_latency_ms !== null ? `${(t.avg_latency_ms / 1000).toFixed(1)}s` : "—"}
                sub={t.p95_latency_ms !== null ? `p95 ${(t.p95_latency_ms / 1000).toFixed(1)}s` : undefined}
              />
              <StatTile
                label="Token"
                value={formatNumber(t.total_tokens)}
                sub={t.avg_tokens_per_run !== null ? `TB ${formatNumber(t.avg_tokens_per_run)}/lượt` : undefined}
              />
              <StatTile label="Chi phí ước tính" value={formatUsd(t.estimated_cost_usd)} sub={`${formatNumber(t.pending_reviews)} chờ duyệt · ${formatNumber(t.errors)} lỗi`} />
            </div>
            <DailyChart series={data.series} />
            <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-3">
              <BarList title="Use case tham gia" data={data.by_use_case} />
              <BarList title="Nhánh xử lý" data={data.by_handler} labels={HANDLER_LABELS} />
              <BarList title="Ý định (UC-01)" data={data.by_intent} />
              <BarList title="Reviewer UC-08" data={data.uc08_verdicts} labels={VERDICT_LABELS} />
              <BarList title="Nhân viên duyệt" data={data.staff_reviews} labels={STATUS_LABELS} />
              <BarList title={`Ticket (${data.tickets.total})`} data={data.tickets.by_status} labels={STATUS_LABELS} />
            </div>
          </div>
        ) : null}
      </Panel>
      <EvalDashboard workspaceId={workspaceId} />
    </div>
  );
}
