"use client";
import { AlertTriangle } from "lucide-react";
import { BizCareIcon } from "@/components/ui/BizCareIcon";

import React, { useState } from "react";
import { Button } from "@/components/ui/Button";
import { AuroraBackground } from "@/components/ui/AuroraBackground";
import { Spinner } from "@/components/ui/Spinner";
import { STAFF_UI_TEXT } from "@/config/constants";
import {
  DEMO_ACCOUNTS,
  getDemoAccountPassword,
  isDemoAccountsEnabled,
} from "@/config/demoAccounts";
import { authService } from "@/services/authService";
import { User, WorkspaceInfo } from "@/types/auth";

interface StaffAuthGateProps {
  onAuthenticated: (user: User, workspaces: WorkspaceInfo[]) => void;
}

const INPUT =
  "w-full rounded-md border border-edgeHair bg-surface px-3 py-2 text-sm text-ink placeholder:text-ink-mute " +
  "motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 " +
  "focus-visible:border-accent/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/25";

/** Login gate for the Staff Inbox: only staff/owner accounts may enter. */
export function StaffAuthGate({ onAuthenticated }: StaffAuthGateProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    setIsLoading(true);
    try {
      const session = await authService.login(username, password);
      if (session.user.role !== "staff" && session.user.role !== "owner") {
        await authService.logout();
        throw new Error(STAFF_UI_TEXT.ROLE_FORBIDDEN);
      }
      onAuthenticated(session.user, session.workspaces);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : STAFF_UI_TEXT.LOGIN_FAILED);
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <AuroraBackground className="grid min-h-screen place-items-center px-4 py-10" contentClassName="w-full">
      <main id="main-content" tabIndex={-1} className="mx-auto w-full max-w-sm focus:outline-none">
        <div className="mb-6 flex items-center gap-2.5">
          <BizCareIcon className="h-6 w-6 shrink-0" />
          <span className="text-[15px] font-semibold tracking-tight text-ink">BizCare</span>
        </div>

        <form
          onSubmit={handleSubmit}
          className="space-y-5 rounded-lg border border-edgeHair bg-surface p-6 shadow-card"
        >
          <div className="space-y-1">
            <h1 className="text-lg font-semibold tracking-tight text-ink">
              {STAFF_UI_TEXT.LOGIN_TITLE}
            </h1>
            <p className="text-[13px] leading-relaxed text-ink-soft">
              {STAFF_UI_TEXT.LOGIN_SUBTITLE}
            </p>
          </div>

          <div className="space-y-1.5">
            <label htmlFor="staff-username" className="block text-[12px] font-medium text-ink-soft">
              {STAFF_UI_TEXT.USERNAME_LABEL}
            </label>
            <input
              id="staff-username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              required
              className={INPUT}
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="staff-password" className="block text-[12px] font-medium text-ink-soft">
              {STAFF_UI_TEXT.PASSWORD_LABEL}
            </label>
            <input
              id="staff-password"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              required
              className={INPUT}
            />
          </div>

          <div aria-live="assertive" aria-atomic="true">
            {error && (
              <p className="flex items-start gap-1.5 rounded-md border border-status-urgent/25 bg-status-urgent/[0.06] px-3 py-2 text-[12px] text-status-urgent">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={2} aria-hidden="true" />
                <span>{error}</span>
              </p>
            )}
          </div>

          <Button type="submit" disabled={isLoading} className="w-full">
            {isLoading ? (
              <span className="inline-flex items-center gap-2">
                <Spinner size="sm" />
                {STAFF_UI_TEXT.LOGGING_IN}
              </span>
            ) : (
              STAFF_UI_TEXT.LOGIN_BUTTON
            )}
          </Button>

          {isDemoAccountsEnabled() && (
            <div className="space-y-2 border-t border-edgeHair pt-3">
              <div className="text-[11px] font-semibold text-ink-soft">
                Chọn nhanh tài khoản mẫu (Demo)
              </div>
              <div className="space-y-1.5">
                {DEMO_ACCOUNTS.filter((acc) => acc.role === "staff" || acc.role === "owner").map(
                  (acc) => (
                    <button
                      key={acc.username}
                      type="button"
                      disabled={isLoading}
                      onClick={() => {
                        setUsername(acc.username);
                        setPassword(getDemoAccountPassword());
                        setError(null);
                      }}
                      className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-md border border-edgeHair bg-surface-subtle px-2.5 py-2 text-left text-xs motion-safe:transition-colors hover:border-accent/50 hover:bg-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/30 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <div className="min-w-0">
                        <div className="truncate font-semibold text-ink">{acc.label}</div>
                        <div className="truncate text-[10.5px] text-ink-mute">
                          <code className="font-mono text-ink-soft">{acc.username}</code> · {acc.workspaceLabel}
                        </div>
                      </div>
                      <span className="shrink-0 rounded-full border border-edgeHair bg-surface px-2 py-0.5 text-[10px] font-semibold text-ink-soft">
                        {acc.role === "owner" ? "Owner" : "Staff"}
                      </span>
                    </button>
                  )
                )}
              </div>
            </div>
          )}
        </form>
      </main>
    </AuroraBackground>
  );
}
