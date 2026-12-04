"use client";

import React, { useCallback, useEffect, useState } from "react";
import { SESSION_UI_TEXT } from "@/config/constants";
import { authService } from "@/services/authService";
import { SessionInfo } from "@/types/auth";
import { SkeletonLine } from "@/components/ui/Skeleton";
import { Button } from "@/components/ui/Button";

interface SessionsPanelProps {
  onNotify?: (tone: "success" | "error", message: string) => void;
  onSessionRevoked?: () => void;
}

function formatSessionDate(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("vi-VN", {
    dateStyle: "short",
    timeStyle: "short",
  });
}

/** Lists the account's active sessions and lets the user revoke the other devices. */
export function SessionsPanel({ onNotify, onSessionRevoked }: SessionsPanelProps) {
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [revoking, setRevoking] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await authService.listSessions();
      setSessions(list);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : SESSION_UI_TEXT.ERROR);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleRevoke = async () => {
    setRevoking(true);
    try {
      const result = await authService.revokeOtherSessions(true);
      onNotify?.(
        "success",
        result.revoked_count > 0 ? SESSION_UI_TEXT.SUCCESS : SESSION_UI_TEXT.REVOKED_NONE
      );
      onSessionRevoked?.();
      setConfirming(false);
      await load();
    } catch (err: unknown) {
      onNotify?.(
        "error",
        err instanceof Error ? err.message : SESSION_UI_TEXT.ERROR
      );
    } finally {
      setRevoking(false);
    }
  };

  return (
    <section aria-label={SESSION_UI_TEXT.TITLE} className="space-y-3">
      <div>
        <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700 dark:text-slate-200">
          {SESSION_UI_TEXT.TITLE}
        </h3>
        <p className="mt-0.5 text-[11px] leading-relaxed text-slate-600 dark:text-slate-400">
          {SESSION_UI_TEXT.SUBTITLE}
        </p>
      </div>

      {loading ? (
        <div className="space-y-2" aria-busy="true" aria-label={SESSION_UI_TEXT.LOADING}>
          {[0, 1, 2].map((i) => (
            <div
              key={i}
              className="rounded-xl border border-slate-900/[0.06] bg-white/60 px-3 py-2.5 dark:border-white/[0.06] dark:bg-ink-850/60"
            >
              <SkeletonLine className="w-1/2" />
              <SkeletonLine className="mt-2 w-2/3" />
            </div>
          ))}
        </div>
      ) : error ? (
        <div className="rounded-xl border border-rose-500/25 bg-rose-500/10 px-3 py-2.5 text-[11px] text-rose-700 dark:text-rose-300">
          <p className="leading-relaxed">{error || SESSION_UI_TEXT.ERROR}</p>
          <button
            type="button"
            onClick={() => void load()}
            className="mt-2 cursor-pointer rounded-md font-semibold underline underline-offset-2 motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
          >
            {SESSION_UI_TEXT.RETRY}
          </button>
        </div>
      ) : sessions.length === 0 ? (
        <p className="rounded-xl border border-slate-900/[0.06] bg-white/60 px-3 py-4 text-center text-[11px] text-slate-600 dark:border-white/[0.06] dark:bg-ink-850/60 dark:text-slate-400">
          {SESSION_UI_TEXT.EMPTY}
        </p>
      ) : (
        <ul className="space-y-2">
          {sessions.map((session, index) => (
            <li
              key={session.session_id}
              className="motion-safe:animate-enter rounded-xl border border-slate-900/[0.06] bg-white/70 px-3 py-2.5 dark:border-white/[0.06] dark:bg-ink-850/70"
              style={{ animationDelay: `${index * 40}ms` }}
            >
              <div className="flex items-center justify-between gap-2">
                <code className="truncate font-mono text-[11px] font-semibold text-slate-800 dark:text-slate-100">
                  {session.session_id}
                </code>
                {session.is_current && (
                  <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-500/25 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700 dark:text-emerald-400">
                    <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                    {SESSION_UI_TEXT.CURRENT_BADGE}
                  </span>
                )}
              </div>
              <dl className="mt-1.5 grid grid-cols-1 gap-0.5 text-[10px] text-slate-600 dark:text-slate-400 sm:grid-cols-2">
                <div className="flex gap-1">
                  <dt>{SESSION_UI_TEXT.CREATED_LABEL}:</dt>
                  <dd className="font-mono">{formatSessionDate(session.created_at)}</dd>
                </div>
                <div className="flex gap-1">
                  <dt>{SESSION_UI_TEXT.EXPIRES_LABEL}:</dt>
                  <dd className="font-mono">{formatSessionDate(session.expires_at)}</dd>
                </div>
              </dl>
            </li>
          ))}
        </ul>
      )}

      {!loading && !error && sessions.length > 0 && (
        <div className="border-t border-slate-900/[0.06] pt-3 dark:border-white/[0.06]">
          {confirming ? (
            <div className="space-y-2">
              <p className="text-[11px] leading-relaxed text-slate-600 dark:text-slate-400">
                {SESSION_UI_TEXT.CONFIRM_PROMPT}
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="danger"
                  onClick={() => void handleRevoke()}
                  disabled={revoking}
                >
                  {revoking ? SESSION_UI_TEXT.REVOKING : SESSION_UI_TEXT.CONFIRM}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => setConfirming(false)}
                  disabled={revoking}
                >
                  {SESSION_UI_TEXT.CANCEL}
                </Button>
              </div>
            </div>
          ) : (
            <Button
              type="button"
              size="sm"
              variant="danger"
              onClick={() => setConfirming(true)}
              className="w-full"
            >
              {SESSION_UI_TEXT.REVOKE_OTHERS}
            </Button>
          )}
        </div>
      )}
    </section>
  );
}
