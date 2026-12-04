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

/** Login gate for the Staff Inbox: only staff/owner accounts may enter (P3-T14 RBAC). */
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
    <AuroraBackground className="grid min-h-screen place-items-center p-4" contentClassName="w-full">
      <form
        onSubmit={handleSubmit}
        className="mx-auto w-full max-w-sm space-y-4 rounded-2xl border border-slate-900/[0.08] bg-white/80 p-6 shadow-glass backdrop-blur-md motion-safe:animate-enter dark:border-white/[0.08] dark:bg-ink-900/85"
      >
        <div className="space-y-1">
          <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-tr from-indigo-500 to-violet-500 text-white shadow-glow">
            <svg
              aria-hidden="true"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={2}
              className="h-5 w-5"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M16.5 10.5V6.75a4.5 4.5 0 10-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 002.25-2.25v-6.75a2.25 2.25 0 00-2.25-2.25H6.75a2.25 2.25 0 00-2.25 2.25v6.75a2.25 2.25 0 002.25 2.25z"
              />
            </svg>
          </div>
          <h1 className="text-base font-bold text-slate-900 dark:text-slate-100">
            {STAFF_UI_TEXT.LOGIN_TITLE}
          </h1>
          <p className="text-xs text-slate-600 dark:text-slate-400">
            {STAFF_UI_TEXT.LOGIN_SUBTITLE}
          </p>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="staff-username"
            className="block text-xs font-medium text-slate-700 dark:text-slate-300"
          >
            {STAFF_UI_TEXT.USERNAME_LABEL}
          </label>
          <input
            id="staff-username"
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            autoComplete="username"
            required
            className="w-full rounded-xl border border-slate-200 bg-white/90 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:border-white/10 dark:bg-ink-850/90 dark:text-slate-100"
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="staff-password"
            className="block text-xs font-medium text-slate-700 dark:text-slate-300"
          >
            {STAFF_UI_TEXT.PASSWORD_LABEL}
          </label>
          <input
            id="staff-password"
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="current-password"
            required
            className="w-full rounded-xl border border-slate-200 bg-white/90 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:border-white/10 dark:bg-ink-850/90 dark:text-slate-100"
          />
        </div>

        <div aria-live="assertive" aria-atomic="true">
          {error && (
            <p className="flex items-start gap-1.5 rounded-xl border border-rose-500/25 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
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
    </AuroraBackground>
  );
}
