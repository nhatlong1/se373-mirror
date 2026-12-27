"use client";
import { AlertTriangle, Check, CheckCircle2, Info, Minus, RefreshCw, X, XCircle } from "lucide-react";

import React, { useCallback, useId, useState } from "react";
import { LiveBanner } from "@/components/ui/LiveBanner";
import { SkeletonLine } from "@/components/ui/Skeleton";
import { ConnectionCheck } from "@/types/portalConfig";
import { cn } from "@/utils";

/**
 * Building blocks shared by the Portal configuration panels.
 *
 * Everything here is painted with the semantic slate tokens and stays fully
 * opaque: no `backdrop-filter`, no coloured glow, no per-card entrance
 * animation. Long panes then scroll without a compositor re-blurring a
 * translucent layer under a moving frame.
 */

export const inputClass =
  "w-full rounded-lg border border-edgeControl bg-surface px-3 py-2 text-sm " +
  "text-ink placeholder:text-ink-mute " +
  "motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 " +
  "hover:border-edgeStrong " +
  "focus-visible:border-accent bizcare-focus " +
  "disabled:opacity-60";

/** A quiet section card: hairline edge on a solid, opaque surface. */
export function Panel({
  title,
  description,
  actions,
  tone = "default",
  children,
}: {
  title: string;
  /** Kept for call-site compatibility; internal spec codes are no longer rendered. */
  code?: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  tone?: "default" | "danger";
  children?: React.ReactNode;
}) {
  const isDanger = tone === "danger";
  return (
    <section
      className={cn(
        "rounded-xl border bg-surface shadow-card [contain:layout_paint]",
        isDanger ? "border-status-urgent/30" : "border-edgeHair"
      )}
    >
      <div
        className={cn(
          "flex flex-wrap items-start justify-between gap-x-4 gap-y-3 px-5 py-4",
          children !== undefined && "border-b",
          isDanger
            ? "border-status-urgent/20 bg-status-urgent/[0.04]"
            : "border-edgeHair"
        )}
      >
        <div className="min-w-0">
          <h2
            className={cn(
              "text-[15px] font-semibold tracking-tight",
              isDanger ? "text-status-urgent" : "text-ink"
            )}
          >
            {title}
          </h2>
          {description && (
            <p className="mt-1 max-w-3xl text-xs leading-relaxed text-ink-soft">{description}</p>
          )}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {children !== undefined && <div className="p-5">{children}</div>}
    </section>
  );
}

export interface FieldControlProps {
  id: string;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
}

export interface FieldGroupProps {
  describedBy?: string;
  invalid?: true;
  errorId?: string;
  hintId?: string;
}

export function Field({
  id,
  label,
  hint,
  error,
  children,
}: {
  id?: string;
  label: string;
  hint?: React.ReactNode;
  error?: string | null;
  children: (props: FieldControlProps) => React.ReactNode;
}) {
  const generatedId = useId();
  const controlId = id ?? generatedId;
  const hintId = `${controlId}-hint`;
  const errorId = `${controlId}-error`;
  const hasError = Boolean(error);
  const describedBy = hasError ? errorId : hint ? hintId : undefined;
  const controlProps: FieldControlProps = {
    id: controlId,
    ...(describedBy ? { "aria-describedby": describedBy } : {}),
    ...(hasError ? { "aria-invalid": true } : {}),
  };

  return (
    <div className="block">
      <label htmlFor={controlId} className="mb-1.5 block text-xs font-medium text-ink-soft">
        {label}
      </label>
      {children(controlProps)}
      {error ? (
        <span id={errorId} role="alert" className="mt-1 block text-[11px] text-status-urgent">
          {error}
        </span>
      ) : hint ? (
        <span id={hintId} className="mt-1 block text-[11px] leading-relaxed text-ink-mute">
          {hint}
        </span>
      ) : null}
    </div>
  );
}

export function FieldGroup({
  label,
  hint,
  error,
  children,
}: {
  label: string;
  hint?: React.ReactNode;
  error?: string | null;
  children: React.ReactNode | ((props: FieldGroupProps) => React.ReactNode);
}) {
  const groupId = useId();
  const hintId = `${groupId}-hint`;
  const errorId = `${groupId}-error`;
  const hasError = Boolean(error);
  const describedBy = hasError ? errorId : hint ? hintId : undefined;
  const groupProps: FieldGroupProps = {
    ...(describedBy ? { describedBy } : {}),
    ...(hasError ? { invalid: true, errorId } : {}),
    ...(!hasError && hint ? { hintId } : {}),
  };

  return (
    <fieldset aria-describedby={describedBy} className="m-0 min-w-0 border-0 p-0">
      <legend className="mb-1.5 block w-full p-0 text-xs font-medium text-ink-soft">{label}</legend>
      {typeof children === "function" ? children(groupProps) : children}
      {error ? (
        <span id={errorId} role="alert" className="mt-1 block text-[11px] text-status-urgent">
          {error}
        </span>
      ) : hint ? (
        <span id={hintId} className="mt-1 block text-[11px] leading-relaxed text-ink-mute">
          {hint}
        </span>
      ) : null}
    </fieldset>
  );
}

export type NoticeKind = "success" | "error" | "warning" | "info";

function NoticeIcon({ kind }: { kind: NoticeKind }) {
  const cls = "mt-0.5 h-3.5 w-3.5 shrink-0";
  if (kind === "success") {
    return (
      <CheckCircle2 className={cls} strokeWidth={2} aria-hidden="true" />
    );
  }
  if (kind === "error") {
    return (
      <XCircle className={cls} strokeWidth={2} aria-hidden="true" />
    );
  }
  if (kind === "warning") {
    return (
      <AlertTriangle className={cls} strokeWidth={2} aria-hidden="true" />
    );
  }
  return (
    <Info className={cls} strokeWidth={2} aria-hidden="true" />
  );
}

export function Notice({ kind, children, onClose }: { kind: NoticeKind; children: React.ReactNode; onClose?: () => void }) {
  const styles: Record<NoticeKind, string> = {
    success: "border-status-success/30 bg-status-success/10 text-status-success",
    error: "border-status-urgent/30 bg-status-urgent/[0.08] text-status-urgent",
    warning: "border-status-high/30 bg-status-high/10 text-status-high",
    info: "border-edgeHair bg-surface-subtle text-ink-soft",
  };
  return (
    <div className={cn("flex items-start gap-2 rounded-lg border p-3 text-xs", styles[kind])} role={kind === "error" ? "alert" : "status"}>
      <NoticeIcon kind={kind} />
      <div className="flex-1 leading-relaxed">{children}</div>
      {onClose && (
        <button
          type="button"
          onClick={onClose}
          className="cursor-pointer font-bold opacity-70 motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-100 bizcare-focus focus-visible:rounded"
          aria-label="Đóng thông báo"
        >
          <X className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
        </button>
      )}
    </div>
  );
}

export interface ErrorRetryStateProps {
  message: string;
  onRetry: () => void;
  retrying?: boolean;
  title?: string;
  className?: string;
}

export function ErrorRetryState({
  message,
  onRetry,
  retrying = false,
  title,
  className,
}: ErrorRetryStateProps) {
  return (
    <div
      role="alert"
      className={cn(
        "flex flex-wrap items-start justify-between gap-3 rounded-lg border border-status-urgent/30 bg-status-urgent/[0.08] p-3 text-xs text-status-urgent",
        className
      )}
    >
      <div className="flex min-w-0 flex-1 items-start gap-2">
        <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={2} aria-hidden="true" />
        <div className="min-w-0 flex-1 leading-relaxed">
          {title ? (
            <>
              <span className="font-semibold">{title}:</span> {message}
            </>
          ) : (
            message
          )}
        </div>
      </div>
      <button
        type="button"
        onClick={onRetry}
        disabled={retrying}
        aria-busy={retrying || undefined}
        className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-md border border-status-urgent/35 bg-surface/80 px-2.5 py-1 text-xs font-semibold text-status-urgent motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface disabled:cursor-not-allowed disabled:opacity-60 bizcare-focus"
      >
        <RefreshCw
          className={cn("h-3 w-3", retrying && "motion-safe:animate-spin")}
          strokeWidth={2}
          aria-hidden="true"
        />
        {retrying ? "Đang thử lại..." : "Thử lại"}
      </button>
    </div>
  );
}

function StatusIcon({ state }: { state: "ok" | "fail" | "na" | "warn" }) {
  const cls = "h-3 w-3";
  if (state === "ok") {
    return (
      <Check className={cls} strokeWidth={2.5} aria-hidden="true" />
    );
  }
  if (state === "fail") {
    return (
      <X className={cls} strokeWidth={2.5} aria-hidden="true" />
    );
  }
  if (state === "warn") {
    return (
      <AlertTriangle className={cls} strokeWidth={2.5} aria-hidden="true" />
    );
  }
  return (
    <Minus className={cls} strokeWidth={2.5} aria-hidden="true" />
  );
}

/** Pass / fail / not measured: always icon + text, never colour alone. */
export function StatusPill({ state, label }: { state: "ok" | "fail" | "na" | "warn"; label?: string }) {
  const map = {
    ok: { cls: "bg-status-success/10 text-status-success border-status-success/30", text: "Đạt" },
    fail: { cls: "bg-status-urgent/10 text-status-urgent border-status-urgent/30", text: "Không đạt" },
    warn: { cls: "bg-status-high/10 text-status-high border-status-high/30", text: "Cần xem" },
    na: { cls: "bg-surface-subtle text-ink-mute border-edgeHair", text: "Chưa đo" },
  }[state];
  return (
    <span className={cn("inline-flex items-center gap-1 whitespace-nowrap rounded-md border px-2 py-0.5 text-[11px] font-medium", map.cls)}>
      <StatusIcon state={state} />
      {label ?? map.text}
    </span>
  );
}

export function ConnectionCheckList({ checks }: { checks: ConnectionCheck[] }) {
  return (
    <ul className="space-y-2">
      {checks.map((c) => (
        <li key={c.key} className="flex items-start gap-3 text-sm">
          <StatusPill state={c.ok ? "ok" : "fail"} />
          <div className="min-w-0">
            <div className="font-medium">{c.label}</div>
            {c.detail && <div className="break-all text-xs text-ink-mute">{c.detail}</div>}
          </div>
        </li>
      ))}
    </ul>
  );
}

export interface ConnectionCheckBannerProps {
  ok: boolean;
  heading: React.ReactNode;
  checks: ConnectionCheck[];
  meta?: React.ReactNode;
}

export function ConnectionCheckBanner({ ok, heading, checks, meta }: ConnectionCheckBannerProps) {
  return (
    <LiveBanner
      tone={ok ? "success" : "error"}
      unstyled
      className={cn(
        "rounded-lg border p-4",
        ok ? "border-accent/25 bg-accent-soft" : "border-status-urgent/25 bg-status-urgent/[0.06]"
      )}
    >
      {meta ? (
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-sm font-semibold text-ink">
          <span>{heading}</span>
          {meta}
        </div>
      ) : (
        <div className="mb-3 text-sm font-semibold text-ink">{heading}</div>
      )}
      <ConnectionCheckList checks={checks} />
    </LiveBanner>
  );
}

export interface PanelNotice {
  kind: NoticeKind;
  text: string;
}

export function usePanelAction() {
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<PanelNotice | null>(null);

  const run = useCallback(async (name: string, fn: () => Promise<void>): Promise<boolean> => {
    setBusy(name);
    setNotice(null);
    try {
      await fn();
      return true;
    } catch (e: unknown) {
      setNotice({ kind: "error", text: e instanceof Error ? e.message : String(e) });
      return false;
    } finally {
      setBusy(null);
    }
  }, []);

  return { busy, notice, setNotice, run };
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
