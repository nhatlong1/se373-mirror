"use client";

import React, { useEffect, useMemo, useState } from "react";
import { portalConfigService } from "@/services/portalConfigService";
import { EvalCheck, EvalRunDetail, EvalRunSummary } from "@/types/portalConfig";
import { LoadingRow, Notice, Panel, StatusPill, formatDateTime, inputClass } from "./shared";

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

/** S10 eval dashboard: reads evals/results/<tag>/<stamp>/results.json written by `python -m evals.run`. */
export function EvalDashboard({ workspaceId }: { workspaceId: string }) {
  const [runs, setRuns] = useState<EvalRunSummary[] | null>(null);
  const [selected, setSelected] = useState<string>("");
  const [compare, setCompare] = useState<string>("");
  const [detail, setDetail] = useState<EvalRunDetail | null>(null);
  const [baseline, setBaseline] = useState<EvalRunDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<Record<string, boolean>>({});

  useEffect(() => {
    let cancelled = false;
    portalConfigService
      .listEvalRuns(workspaceId)
      .then((r) => {
        if (cancelled) return;
        setRuns(r);
        if (r.length > 0) setSelected(runKey(r[0]));
        if (r.length > 1) setCompare(runKey(r[1]));
      })
      .catch((e: unknown) => !cancelled && setError(e instanceof Error ? e.message : String(e)));
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  useEffect(() => {
    if (!selected) return;
    const [tag, stamp] = selected.split("/");
    portalConfigService.getEvalRun(workspaceId, tag, stamp).then(setDetail).catch((e) => setError(String(e)));
  }, [workspaceId, selected]);

  useEffect(() => {
    if (!compare) return setBaseline(null);
    const [tag, stamp] = compare.split("/");
    portalConfigService.getEvalRun(workspaceId, tag, stamp).then(setBaseline).catch(() => setBaseline(null));
  }, [workspaceId, compare]);

  const baselineValues = useMemo(() => {
    const map = new Map<string, unknown>();
    baseline?.suites.forEach((s) => s.checks.forEach((c) => map.set(`${s.uc}::${c.name}`, c.value)));
    return map;
  }, [baseline]);

  const label = (r: EvalRunSummary) => `${r.tag} · ${formatDateTime(r.started_at)} · ${r.mode ?? ""}`;

  return (
    <Panel
      code="S10"
      title="Dashboard eval"
      description={
        <>
          Đọc file kết quả có cấu trúc của runner (<code>python -m evals.run --all --tag &lt;nhãn&gt;</code> →{" "}
          <code>evals/results/&lt;nhãn&gt;/&lt;thời điểm&gt;/results.json</code>). Chọn hai lần chạy để so sánh regression (de_tai_03 §6.3).
          “Chưa đo” = tiêu chí cần LLM/thành phần chưa chạy, không phải đạt.
        </>
      }
    >
      {error && <Notice kind="error">{error}</Notice>}
      {runs === null ? (
        <LoadingRow />
      ) : runs.length === 0 ? (
        <Notice kind="info">
          Chưa có kết quả eval. Chạy <code>backend\.venv\Scripts\python -m evals.run --all --offline --tag baseline</code> ở thư mục gốc repo rồi tải lại.
        </Notice>
      ) : (
        <div className="space-y-4">
          <div className="grid md:grid-cols-2 gap-3">
            <label className="text-xs font-semibold">
              Lần chạy
              <select className={`${inputClass} mt-1`} value={selected} onChange={(e) => setSelected(e.target.value)}>
                {runs.map((r) => (
                  <option key={runKey(r)} value={runKey(r)}>
                    {label(r)} — {r.passed} đạt / {r.failed} không đạt / {r.not_measured} chưa đo
                  </option>
                ))}
              </select>
            </label>
            <label className="text-xs font-semibold">
              So sánh với (bản trước cải tiến)
              <select className={`${inputClass} mt-1`} value={compare} onChange={(e) => setCompare(e.target.value)}>
                <option value="">— Không so sánh —</option>
                {runs
                  .filter((r) => runKey(r) !== selected)
                  .map((r) => (
                    <option key={runKey(r)} value={runKey(r)}>
                      {label(r)}
                    </option>
                  ))}
              </select>
            </label>
          </div>

          {detail && (
            <div className="space-y-2">
              <div className="text-[11px] text-zinc-500">
                Model: <code>{showValue(detail.meta.model) === "—" ? "không dùng LLM" : showValue(detail.meta.model)}</code> · dataset sha256{" "}
                <code>{String(detail.meta.dataset_combined_sha256 ?? "chưa đóng băng").slice(0, 16)}</code>
              </div>
              {detail.suites.map((s) => {
                const isOpen = open[s.uc] ?? false;
                const usage = s.usage as Record<string, number | undefined>;
                return (
                  <div key={s.uc} className="rounded-xl border border-zinc-200 dark:border-zinc-800 overflow-hidden">
                    <button
                      onClick={() => setOpen({ ...open, [s.uc]: !isOpen })}
                      className="w-full flex flex-wrap items-center gap-3 px-4 py-3 text-left hover:bg-zinc-50 dark:hover:bg-zinc-800/50"
                      aria-expanded={isOpen}
                    >
                      <span className="text-zinc-400 text-xs">{isOpen ? "▾" : "▸"}</span>
                      <span className="font-mono text-xs font-bold uppercase">{s.uc}</span>
                      <span className="text-sm font-medium flex-1 min-w-[10rem]">{s.title}</span>
                      <StatusPill state={suiteState(s.status)} label={s.status} />
                      <span className="text-[11px] text-zinc-500 tabular-nums">
                        ✓ {s.passed} · ✕ {s.failed} · – {s.not_measured}
                      </span>
                    </button>
                    {isOpen && (
                      <div className="px-4 pb-4 space-y-2">
                        {s.blocked_reason && <Notice kind="info">Chưa đo đầy đủ: {s.blocked_reason}</Notice>}
                        <table className="w-full text-xs">
                          <thead className="text-zinc-500">
                            <tr className="text-left">
                              <th className="py-1.5 font-semibold">Tiêu chí</th>
                              <th className="py-1.5 font-semibold">Ngưỡng</th>
                              <th className="py-1.5 font-semibold">Giá trị</th>
                              {baseline && <th className="py-1.5 font-semibold">So với bản trước</th>}
                              <th className="py-1.5 font-semibold">Kết quả</th>
                            </tr>
                          </thead>
                          <tbody>
                            {s.checks.map((c) => {
                              const before = baselineValues.get(`${s.uc}::${c.name}`);
                              return (
                                <tr key={c.name} className="border-t border-zinc-100 dark:border-zinc-800 align-top">
                                  <td className="py-1.5 pr-2">
                                    {c.name}
                                    {c.detail && <div className="text-[10px] text-zinc-500">{c.detail}</div>}
                                  </td>
                                  <td className="py-1.5 pr-2 font-mono">{c.target}</td>
                                  <td className="py-1.5 pr-2 font-mono tabular-nums">{showValue(c.value)}</td>
                                  {baseline && (
                                    <td className="py-1.5 pr-2 font-mono tabular-nums text-zinc-500">
                                      {showValue(before)} {delta(c.value, before) && <span>({delta(c.value, before)})</span>}
                                    </td>
                                  )}
                                  <td className="py-1.5">
                                    <StatusPill state={checkState(c)} />
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                        {usage && usage.turns ? (
                          <div className="text-[11px] text-zinc-500">
                            {usage.turns} lượt, {usage.llm_calls ?? 0} lần gọi LLM · token TB {showValue(usage.tokens_avg)} (p95{" "}
                            {showValue(usage.tokens_p95)}) · chi phí TB ${showValue(usage.cost_usd_avg)} · độ trễ TB {showValue(usage.latency_s_avg)}s (p95{" "}
                            {showValue(usage.latency_s_p95)}s)
                          </div>
                        ) : null}
                        {s.notes.map((n, i) => (
                          <div key={i} className="text-[11px] text-zinc-500">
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
    </Panel>
  );
}
