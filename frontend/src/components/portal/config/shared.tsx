"use client";

import React from "react";
import { cn } from "@/utils";
import { SkeletonLine } from "@/components/ui/Skeleton";

/** Building blocks shared by the S6–S11 panels (same look as the knowledge block of the portal). */

export const inputClass =
  "w-full rounded-xl border border-slate-200 dark:border-white/10 bg-white/90 dark:bg-ink-850/90 px-3 py-2 text-sm " +
  "text-slate-900 dark:text-slate-100 placeholder:text-slate-400 " +
  "motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 " +
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 " +
  "disabled:opacity-60";

export function Panel({
  title,
  code,
  description,
  actions,
  children,
}: {
  title: string;
  code?: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-2xl border border-slate-900/[0.08] bg-white/80 p-5 shadow-glass backdrop-blur-md dark:border-white/[0.08] dark:bg-ink-900/85">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-base font-bold">
            {code && (
              <span className="rounded bg-slate-900/[0.06] px-1.5 py-0.5 font-mono text-[10px] text-slate-600 dark:bg-white/10 dark:text-slate-400">
                {code}
              </span>
            )}
            {title}
          </h2>
          {description && <p className="mt-1 max-w-3xl text-xs leading-relaxed text-slate-600 dark:text-slate-400">{description}</p>}
        </div>
        {actions && <div className="flex items-center gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  );
}

export function Field({
  label,
  hint,
  error,
  children,
}: {
  label: string;
  hint?: React.ReactNode;
  error?: string | null;
  children: React.ReactNode;
}) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-semibold text-slate-700 dark:text-slate-300">{label}</span>
      {children}
      {error ? (
        <span className="mt-1 block text-[11px] text-rose-600 dark:text-rose-400">{error}</span>
      ) : hint ? (
        <span className="mt-1 block text-[11px] text-slate-600 dark:text-slate-400">{hint}</span>
      ) : null}
    </label>
  );
}

export type NoticeKind = "success" | "error" | "info";

function NoticeIcon({ kind }: { kind: NoticeKind }) {
  const cls = "mt-0.5 h-3.5 w-3.5 shrink-0";
  if (kind === "success") {
    return (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className={cls}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
      </svg>
    );
  }
  if (kind === "error") {
    return (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className={cls}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M9.75 9.75l4.5 4.5m0-4.5l-4.5 4.5M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
      </svg>
    );
  }
  return (
    <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className={cls}>
      <path strokeLinecap="round" strokeLinejoin="round" d="M11.25 11.25l.041-.02a.75.75 0 011.063.852l-.708 2.836a.75.75 0 001.063.853l.041-.021M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9-3.75h.008v.008H12V8.25z" />
    </svg>
  );
}

export function Notice({ kind, children, onClose }: { kind: NoticeKind; children: React.ReactNode; onClose?: () => void }) {
  const styles: Record<NoticeKind, string> = {
    success: "border-emerald-500/25 bg-emerald-500/10 text-emerald-800 dark:text-emerald-300",
    error: "border-rose-500/25 bg-rose-500/10 text-rose-700 dark:text-rose-300",
    info: "border-indigo-500/25 bg-indigo-500/10 text-indigo-700 dark:text-indigo-300",
  };
  return (
    <div className={cn("flex items-start gap-2 rounded-xl border p-3 text-xs", styles[kind])} role={kind === "error" ? "alert" : "status"}>
      <NoticeIcon kind={kind} />
      <div className="flex-1 leading-relaxed">{children}</div>
      {onClose && (
        <button type="button" onClick={onClose} className="cursor-pointer font-bold opacity-70 motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500" aria-label="Đóng thông báo">
          <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-3.5 w-3.5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      )}
    </div>
  );
}

function StatusIcon({ state }: { state: "ok" | "fail" | "na" | "warn" }) {
  const cls = "h-3 w-3";
  if (state === "ok") {
    return (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5} className={cls}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M4.5 12.75l6 6 9-13.5" />
      </svg>
    );
  }
  if (state === "fail") {
    return (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5} className={cls}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
      </svg>
    );
  }
  if (state === "warn") {
    return (
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5} className={cls}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M12 8.25v4.5m0 3h.008M12 3l9 18H3l9-18z" />
      </svg>
    );
  }
  return (
    <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5} className={cls}>
      <path strokeLinecap="round" strokeLinejoin="round" d="M5 12h14" />
    </svg>
  );
}

/** Pass / fail / not measured: always icon + text, never colour alone. */
export function StatusPill({ state, label }: { state: "ok" | "fail" | "na" | "warn"; label?: string }) {
  const map = {
    ok: { cls: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 border-emerald-500/30", text: "Đạt" },
    fail: { cls: "bg-rose-500/10 text-rose-700 dark:text-rose-400 border-rose-500/30", text: "Không đạt" },
    warn: { cls: "bg-amber-500/10 text-amber-700 dark:text-amber-400 border-amber-500/30", text: "Cần xem" },
    na: { cls: "bg-slate-500/10 text-slate-600 dark:text-slate-400 border-slate-500/30", text: "Chưa đo" },
  }[state];
  return (
    <span className={cn("inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-semibold", map.cls)}>
      <StatusIcon state={state} />
      {label ?? map.text}
    </span>
  );
}

export function LoadingRow({ text = "Đang tải..." }: { text?: string }) {
  return (
    <div className="space-y-3 py-6" aria-busy="true" aria-label={text}>
      <SkeletonLine className="w-1/3" />
      <SkeletonLine className="w-full" />
      <SkeletonLine className="w-4/5" />
    </div>
  );
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("vi-VN", { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit", year: "numeric" });
}

export function formatUsd(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  if (value === 0) return "$0";
  return value < 0.01 ? `$${value.toFixed(5)}` : `$${value.toFixed(3)}`;
}

export function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return value.toLocaleString("vi-VN");
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
