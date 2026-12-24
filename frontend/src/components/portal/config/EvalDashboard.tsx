"use client";
import { ChevronDown, ChevronRight } from "lucide-react";

import React, { useEffect, useMemo, useState } from "react";
import { PortalApiError, portalConfigService } from "@/services/portalConfigService";
import { EvalCheck, EvalRunDetail, EvalRunSummary } from "@/types/portalConfig";
import { LoadingRow, Notice, Panel, StatusPill, formatDateTime, inputClass } from "./shared";
import { EVAL_STATUS_LABELS, getUseCaseLabel } from "@/config/labels";

const FORBIDDEN_EVAL_MESSAGE =
  "Bảng đánh giá chất lượng toàn hệ thống chỉ dành cho quản trị viên nền tảng (platform admin).";

function checkState(c: EvalCheck): "ok" | "fail" | "na" {
  return c.passed === true ? "ok" : c.passed === false ? "fail" : "na";
}

function suiteState(status: string): "ok" | "fail" | "na" | "warn" {
  if (status === "ok") return "ok";
  if (status === "failed") return "fail";
  if (status === "partial") return "warn";
  return "na";
}

function showValue(v: unknown): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(3);
  if (typeof v === "string") return v;
  return JSON.stringify(v);
}

function delta(a: unknown, b: unknown): string | null {
  if (typeof a !== "number" || typeof b !== "number") return null;
  const d = a - b;
  if (Math.abs(d) < 1e-9) return "=";
  return `${d > 0 ? "▲" : "▼"} ${Math.abs(d) < 1 ? Math.abs(d).toFixed(3) : Math.abs(d).toFixed(1)}`;
}

const runKey = (r: { tag: string; stamp: string }) => `${r.tag}/${r.stamp}`;

/** Eval dashboard: reads evals/results/<tag>/<stamp>/results.json written by `python -m evals.run`. */
export function EvalDashboard({ workspaceId }: { workspaceId: string }) {
  const [runs, setRuns] = useState<EvalRunSummary[] | null>(null);
  const [selected, setSelected] = useState<string>("");
  const [compare, setCompare] = useState<string>("");
  const [detail, setDetail] = useState<EvalRunDetail | null>(null);
  const [baseline, setBaseline] = useState<EvalRunDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [forbidden, setForbidden] = useState<boolean>(false);
  const [open, setOpen] = useState<Record<string, boolean>>({});

  useEffect(() => {
    let cancelled = false;
    setRuns(null);
    setSelected("");
    setCompare("");
    setDetail(null);
    setBaseline(null);
    setError(null);
    setForbidden(false);
    portalConfigService
      .listEvalRuns(workspaceId)
      .then((r) => {
        if (cancelled) return;
        setRuns(r);
        if (r.length > 0) setSelected(runKey(r[0]));
        if (r.length > 1) setCompare(runKey(r[1]));
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        if (e instanceof PortalApiError && e.status === 403) {
          setForbidden(true);
          return;
        }
        setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    const [tag, stamp] = selected.split("/");
    portalConfigService
      .getEvalRun(workspaceId, tag, stamp)
      .then((d) => !cancelled && setDetail(d))
      .catch((e: unknown) => {
        if (cancelled) return;
        if (e instanceof PortalApiError && e.status === 403) {
          setForbidden(true);
          return;
        }
        setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, selected]);

  useEffect(() => {
    if (!compare) return setBaseline(null);
    let cancelled = false;
    const [tag, stamp] = compare.split("/");
    portalConfigService
      .getEvalRun(workspaceId, tag, stamp)
      .then((d) => !cancelled && setBaseline(d))
      .catch(() => !cancelled && setBaseline(null));
    return () => {
      cancelled = true;
    };
  }, [workspaceId, compare]);

  const baselineValues = useMemo(() => {
    const map = new Map<string, unknown>();
    baseline?.suites.forEach((s) => s.checks.forEach((c) => map.set(`${s.uc}::${c.name}`, c.value)));
    return map;
  }, [baseline]);

  const label = (r: EvalRunSummary) => `${r.tag} · ${formatDateTime(r.started_at)} · ${r.mode ?? ""}`;

  return (
    <Panel
      title="Đánh giá chất lượng"
      description="Kết quả đánh giá chất lượng của các lần chạy gần đây. Chọn hai lần chạy để so sánh mức thay đổi. “Chưa đo” nghĩa là tiêu chí chưa có dữ liệu, không phải đã đạt."
    >
      {forbidden ? (
        <Notice kind="info">{FORBIDDEN_EVAL_MESSAGE}</Notice>
      ) : (
        <>
          {error && <Notice kind="error">{error}</Notice>}
          {runs === null ? (
            !error && <LoadingRow />
          ) : runs.length === 0 ? (
        <Notice kind="info">
          Chưa có kết quả đánh giá. Hãy chạy đánh giá rồi tải lại trang.
        </Notice>
      ) : (
        <div className="space-y-4">
          <div className="grid md:grid-cols-2 gap-3">
            <label className="text-xs font-medium text-ink-soft">
              Lần chạy
              <span className="relative mt-1 block">
                <select
                  className={`${inputClass} cursor-pointer appearance-none pr-8`}
                  value={selected}
                  onChange={(e) => setSelected(e.target.value)}
                >
                  {runs.map((r) => (
                    <option key={runKey(r)} value={runKey(r)}>
                      {label(r)} — {r.passed} đạt / {r.failed} không đạt / {r.not_measured} chưa đo
                    </option>
                  ))}
                </select>
                <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-mute" aria-hidden="true" />
              </span>
            </label>
            <label className="text-xs font-medium text-ink-soft">
              So sánh với (bản trước cải tiến)
              <span className="relative mt-1 block">
                <select
                  className={`${inputClass} cursor-pointer appearance-none pr-8`}
                  value={compare}
                  onChange={(e) => setCompare(e.target.value)}
                >
                  <option value="">— Không so sánh —</option>
                  {runs
                    .filter((r) => runKey(r) !== selected)
                    .map((r) => (
                      <option key={runKey(r)} value={runKey(r)}>
                        {label(r)}
                      </option>
                    ))}
                </select>
                <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-mute" aria-hidden="true" />
              </span>
            </label>
          </div>

          {detail && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-lg border border-edgeHair bg-surface-subtle/60 px-3.5 py-2 text-[11.5px] text-ink-soft">
                <span>
                  Mô hình:{" "}
                  <span className="rounded border border-edgeHair bg-surface px-1.5 py-0.5 text-[11px] text-ink">
                    {showValue(detail.meta.model) === "—" ? "không dùng AI" : showValue(detail.meta.model)}
                  </span>
                </span>
              </div>
              {detail.suites.map((s) => {
                const isOpen = open[s.uc] ?? false;
                const usage = s.usage as Record<string, number | undefined>;
                return (
                  <div key={s.uc} className="overflow-hidden rounded-xl border border-edgeHair bg-surface">
                    <button
                      onClick={() => setOpen({ ...open, [s.uc]: !isOpen })}
                      className="w-full flex flex-wrap items-center gap-3 px-4 py-3 text-left motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle bizcare-focus"
                      aria-expanded={isOpen}
                    >
                      <ChevronRight className={`h-4 w-4 shrink-0 text-ink-mute transition-transform duration-150 ${isOpen ? "rotate-90" : ""}`} strokeWidth={2} aria-hidden="true" />
                      <span className="text-xs font-semibold text-ink-soft">{getUseCaseLabel(s.uc)}</span>
                      <span className="text-sm font-medium flex-1 min-w-[10rem] text-ink">{s.title}</span>
                      <StatusPill state={suiteState(s.status)} label={EVAL_STATUS_LABELS[s.status] ?? "Chưa xác định"} />
                      <span className="text-[11px] tabular-nums">
                        <span className="text-status-success">✓ {s.passed}</span>
                        <span className="text-ink-mute"> · </span>
                        <span className={s.failed > 0 ? "font-semibold text-status-urgent" : "text-ink-mute"}>✕ {s.failed}</span>
                        <span className="text-ink-mute"> · </span>
                        <span className="text-ink-mute">– {s.not_measured}</span>
                      </span>
                    </button>
                    {isOpen && (
                      <div className="px-4 pb-4 space-y-2">
                        {s.blocked_reason && <Notice kind="info">Chưa đo đầy đủ: {s.blocked_reason}</Notice>}
                        <div className="bizcare-scroll overflow-x-auto rounded-lg border border-edgeHair">
                        <table className="w-full text-xs">
                          <caption className="sr-only">Kết quả đánh giá {s.title}</caption>
                          <thead className="bg-surface-subtle/70 text-[11px] font-semibold uppercase tracking-wide text-ink-mute">
                            <tr className="text-left">
                              <th scope="col" className="px-3 py-2">Tiêu chí</th>
                              <th scope="col" className="px-3 py-2">Ngưỡng</th>
                              <th scope="col" className="px-3 py-2">Giá trị</th>
                              {baseline && <th scope="col" className="px-3 py-2">So với bản trước</th>}
                              <th scope="col" className="px-3 py-2">Kết quả</th>
                            </tr>
                          </thead>
                          <tbody>
                            {s.checks.map((c) => {
                              const before = baselineValues.get(`${s.uc}::${c.name}`);
                              return (
                                <tr
                                  key={c.name}
                                  className="border-t border-edgeHair align-top motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle/40"
                                >
                                  <td className="px-3 py-2 text-ink">
                                    {c.name}
                                    {c.detail && <div className="text-[10px] text-ink-mute">{c.detail}</div>}
                                  </td>
                                  <td className="px-3 py-2 font-mono text-ink-soft">{c.target}</td>
                                  <td className="px-3 py-2 font-mono tabular-nums text-ink">{showValue(c.value)}</td>
                                  {baseline && (
                                    <td className="px-3 py-2 font-mono tabular-nums text-ink-mute">
                                      {showValue(before)} {delta(c.value, before) && <span>({delta(c.value, before)})</span>}
                                    </td>
                                  )}
                                  <td className="px-3 py-2">
                                    <StatusPill state={checkState(c)} />
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                        </div>
                        {usage && usage.turns ? (
                          <div className="text-[11px] text-ink-mute">
                            {usage.turns} lượt, {usage.llm_calls ?? 0} lượt gọi AI · lượng xử lý TB {showValue(usage.tokens_avg)} (p95{" "}
                            {showValue(usage.tokens_p95)}) · chi phí TB ${showValue(usage.cost_usd_avg)} · độ trễ TB {showValue(usage.latency_s_avg)}s (p95{" "}
                            {showValue(usage.latency_s_p95)}s)
                          </div>
                        ) : null}
                        {s.notes.map((n, i) => (
                          <div key={i} className="text-[11px] text-ink-mute">
                            • {n}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
          )}
        </>
      )}
    </Panel>
  );
}
