"use client";

import React, { useCallback, useEffect, useState } from "react";
import { SESSION_UI_TEXT } from "@/config/constants";
import { authService } from "@/services/authService";
import { SessionInfo } from "@/types/auth";
import { SkeletonLine } from "@/components/ui/Skeleton";
import { Button, MIN_TARGET_SIZE_CLASSES } from "@/components/ui/Button";
import { LiveBanner } from "@/components/ui/LiveBanner";
import { SrLiveRegion } from "@/components/ui/SrLiveRegion";
import { TechnicalDetailsDisclosure } from "@/components/ui/TechnicalDetailsDisclosure";
import { cn } from "@/utils";

type RevokeMode = "others" | "all";

interface SessionsPanelProps {
  onNotify?: (tone: "success" | "error", message: string) => void;
  onSessionRevoked?: () => void;
  onCurrentSessionRevoked?: () => void | Promise<void>;
}

function formatSessionDate(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("vi-VN", {
    dateStyle: "short",
    timeStyle: "short",
  });
}

/** Lists the account's active sessions and lets the user revoke other or all devices. */
export function SessionsPanel({
  onNotify,
  onSessionRevoked,
  onCurrentSessionRevoked,
}: SessionsPanelProps) {
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [confirmMode, setConfirmMode] = useState<RevokeMode | null>(null);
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
    let cancelled = false;
    Promise.resolve()
      .then(() => authService.listSessions())
      .then((list) => {
        if (!cancelled) setSessions(list);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : SESSION_UI_TEXT.ERROR);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleRevoke = async () => {
    if (!confirmMode) return;
    const keepCurrent = confirmMode === "others";
    setRevoking(true);
    try {
      const result = await authService.revokeOtherSessions(keepCurrent);
      if (!keepCurrent) {
        authService.clearSession();
        onNotify?.("success", SESSION_UI_TEXT.SUCCESS_ALL);
        onSessionRevoked?.();
        setConfirmMode(null);
        await onCurrentSessionRevoked?.();
        return;
      }
      onNotify?.(
        "success",
        result.revoked_count > 0 ? SESSION_UI_TEXT.SUCCESS : SESSION_UI_TEXT.REVOKED_NONE
      );
      onSessionRevoked?.();
      setConfirmMode(null);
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
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-semibold text-ink">{SESSION_UI_TEXT.TITLE}</h3>
          {!loading && !error && (
            <span className="rounded-full border border-edgeHair bg-surface px-2 py-0.5 text-[10.5px] font-medium tabular-nums text-ink-soft">
              {sessions.length}
            </span>
          )}
        </div>
        <p className="mt-0.5 text-[11.5px] leading-relaxed text-ink-mute">
          {SESSION_UI_TEXT.SUBTITLE}
        </p>
      </div>

      <SrLiveRegion message={loading ? SESSION_UI_TEXT.LOADING : ""} />

      {loading ? (
        <div className="space-y-2" aria-busy="true" aria-label={SESSION_UI_TEXT.LOADING}>
          {[0, 1, 2].map((i) => (
            <div key={i} className="rounded-lg border border-edgeHair bg-surface p-3">
              <SkeletonLine className="w-1/2" />
              <SkeletonLine className="mt-2 w-2/3" />
            </div>
          ))}
        </div>
      ) : error ? (
        <LiveBanner tone="error" className="px-3 py-2.5 text-[11.5px]">
          <p className="leading-relaxed">{error || SESSION_UI_TEXT.ERROR}</p>
          <button
            type="button"
            onClick={() => void load()}
            className={cn(
              "mt-1.5 inline-flex cursor-pointer items-center rounded py-1 font-semibold underline underline-offset-2 motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-80 bizcare-focus",
              MIN_TARGET_SIZE_CLASSES
            )}
          >
            {SESSION_UI_TEXT.RETRY}
          </button>
        </LiveBanner>
      ) : sessions.length === 0 ? (
        <p className="rounded-lg border border-edgeHair bg-surface px-3 py-4 text-center text-[11.5px] text-ink-mute">
          {SESSION_UI_TEXT.EMPTY}
        </p>
      ) : (
        <ul className="bizcare-scroll max-h-52 space-y-2 overflow-y-auto pr-1">
          {sessions.map((session, index) => (
            <li
              key={session.session_id}
              className={cn(
                "rounded-lg px-3 py-2.5",
                session.is_current
                  ? "border border-accent/35 bg-accent-soft/60"
                  : "border border-edgeHair bg-surface"
              )}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-[11.5px] font-semibold text-ink">
                  {session.is_current
                    ? "Phiên đang dùng trên thiết bị này"
                    : `Phiên đăng nhập #${index + 1}`}
                </span>
                {session.is_current && (
                  <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-accent/30 bg-surface px-2 py-0.5 text-[10px] font-semibold text-accent-ink">
                    <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-accent" />
                    {SESSION_UI_TEXT.CURRENT_BADGE}
                  </span>
                )}
              </div>
              <dl className="mt-2 grid grid-cols-2 gap-2 border-t border-edgeHair/60 pt-2">
                <div>
                  <dt className="text-[10px] font-medium text-ink-mute">
                    {SESSION_UI_TEXT.CREATED_LABEL}
                  </dt>
                  <dd className="mt-0.5 font-mono text-[11px] tabular-nums text-ink-soft">
                    {formatSessionDate(session.created_at)}
                  </dd>
                </div>
                <div>
                  <dt className="text-[10px] font-medium text-ink-mute">
                    {SESSION_UI_TEXT.EXPIRES_LABEL}
                  </dt>
                  <dd className="mt-0.5 font-mono text-[11px] tabular-nums text-ink-soft">
                    {formatSessionDate(session.expires_at)}
                  </dd>
                </div>
              </dl>
              <TechnicalDetailsDisclosure className="mt-2 border-t border-edgeHair/60 pt-1.5">
                <div>
                  <div className="text-[10px] text-ink-mute">Mã phiên (session_id)</div>
                  <code className="mt-0.5 block break-all font-mono text-[10.5px] text-ink">
                    {session.session_id}
                  </code>
                </div>
              </TechnicalDetailsDisclosure>
            </li>
          ))}
        </ul>
      )}

      {!loading && !error && sessions.length > 0 && (
        <div className="border-t border-edgeHair pt-3">
          {confirmMode !== null ? (
            <div className="space-y-2.5 rounded-lg border border-status-urgent/30 bg-status-urgent/[0.06] p-3">
              <p className="text-[11.5px] leading-relaxed text-ink">
                {confirmMode === "all"
                  ? SESSION_UI_TEXT.CONFIRM_ALL_PROMPT
                  : SESSION_UI_TEXT.CONFIRM_PROMPT}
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
                  variant="outline"
                  onClick={() => setConfirmMode(null)}
                  disabled={revoking}
                >
                  {SESSION_UI_TEXT.CANCEL}
                </Button>
              </div>
            </div>
          ) : (
            <div className="flex flex-col gap-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setConfirmMode("others")}
                className="w-full"
              >
                {SESSION_UI_TEXT.REVOKE_OTHERS}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="danger"
                onClick={() => setConfirmMode("all")}
                className="w-full"
              >
                {SESSION_UI_TEXT.REVOKE_ALL}
              </Button>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
