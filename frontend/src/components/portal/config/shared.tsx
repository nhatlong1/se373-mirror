"use client";

import React from "react";
import { cn } from "@/utils";

/** Building blocks shared by the S6–S11 panels (same look as the knowledge block of the portal). */

export const inputClass =
  "w-full px-3 py-2 text-sm rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-950 " +
  "text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none focus:ring-2 focus:ring-blue-500 " +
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
    <section className="bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-2xl p-5 shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-3 mb-4">
        <div>
          <h2 className="text-base font-bold flex items-center gap-2">
            {code && (
              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-zinc-100 dark:bg-zinc-800 text-zinc-500">
                {code}
              </span>
            )}
            {title}
          </h2>
          {description && <p className="text-xs text-zinc-500 mt-1 max-w-3xl leading-relaxed">{description}</p>}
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
      <span className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300 mb-1">{label}</span>
      {children}
      {error ? (
        <span className="block text-[11px] text-red-600 dark:text-red-400 mt-1">{error}</span>
      ) : hint ? (
        <span className="block text-[11px] text-zinc-500 mt-1">{hint}</span>
      ) : null}
    </label>
  );
}

export type NoticeKind = "success" | "error" | "info";

export function Notice({ kind, children, onClose }: { kind: NoticeKind; children: React.ReactNode; onClose?: () => void }) {
  const styles: Record<NoticeKind, string> = {
    success: "bg-emerald-50 dark:bg-emerald-950/40 border-emerald-200 dark:border-emerald-900 text-emerald-800 dark:text-emerald-300",
    error: "bg-red-50 dark:bg-red-950/40 border-red-200 dark:border-red-900 text-red-700 dark:text-red-300",
    info: "bg-blue-50 dark:bg-blue-950/40 border-blue-200 dark:border-blue-900 text-blue-700 dark:text-blue-300",
  };
  const icon = { success: "✓", error: "✕", info: "ℹ" }[kind];
  return (
    <div className={cn("p-3 rounded-xl border text-xs flex items-start gap-2", styles[kind])} role={kind === "error" ? "alert" : "status"}>
      <span className="font-bold">{icon}</span>
      <div className="flex-1 leading-relaxed">{children}</div>
      {onClose && (
        <button onClick={onClose} className="font-bold opacity-70 hover:opacity-100" aria-label="Đóng thông báo">
          ✕
        </button>
      )}
    </div>
  );
}

/** Pass / fail / not measured: always icon + text, never colour alone. */
export function StatusPill({ state, label }: { state: "ok" | "fail" | "na" | "warn"; label?: string }) {
  const map = {
    ok: { cls: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 border-emerald-500/30", icon: "✓", text: "Đạt" },
    fail: { cls: "bg-red-500/10 text-red-700 dark:text-red-400 border-red-500/30", icon: "✕", text: "Không đạt" },
    warn: { cls: "bg-amber-500/10 text-amber-700 dark:text-amber-400 border-amber-500/30", icon: "!", text: "Cần xem" },
    na: { cls: "bg-zinc-500/10 text-zinc-600 dark:text-zinc-400 border-zinc-500/30", icon: "–", text: "Chưa đo" },
  }[state];
  return (
    <span className={cn("inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border whitespace-nowrap", map.cls)}>
      <span aria-hidden>{map.icon}</span>
      {label ?? map.text}
    </span>
  );
}

export function LoadingRow({ text = "Đang tải..." }: { text?: string }) {
  return (
    <div className="py-10 text-center text-xs text-zinc-500 flex items-center justify-center gap-2">
      <span className="w-4 h-4 border-2 border-blue-500 border-t-transparent rounded-full animate-spin" aria-hidden />
      {text}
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
