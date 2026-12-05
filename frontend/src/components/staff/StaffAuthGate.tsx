"use client";

import React, { useState } from "react";
import { Button } from "@/components/ui/Button";
import { AuroraBackground } from "@/components/ui/AuroraBackground";
import { Spinner } from "@/components/ui/Spinner";
import { STAFF_UI_TEXT } from "@/config/constants";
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
      <div className="mx-auto w-full max-w-sm">
        <div className="mb-6 flex items-center gap-2.5">
          <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" className="h-5 w-5 text-accent">
            <path
              d="M12 21V8m0 0c0-2.5 2-4.5 4.5-4.5 0 2.5-2 4.5-4.5 4.5Zm0 4c-2.2 0-4-1.8-4-4 2.2 0 4 1.8 4 4Z"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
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
                <svg
                  aria-hidden="true"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                  strokeWidth={2}
                  className="mt-0.5 h-3.5 w-3.5 shrink-0"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    d="M12 9v3.75m0 3.75h.007M10.34 3.94l-8.4 14.54A1.5 1.5 0 003.24 21h17.52a1.5 1.5 0 001.3-2.52l-8.4-14.54a1.5 1.5 0 00-2.6 0z"
                  />
                </svg>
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
        </form>
      </div>
    </AuroraBackground>
  );
}
