"use client";

import React, { useState } from "react";
import { Button } from "@/components/ui/Button";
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
        authService.logout();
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
    <main className="min-h-screen flex items-center justify-center bg-zinc-100 dark:bg-zinc-950 p-4 font-sans">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-sm rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-6 space-y-4 shadow-sm"
      >
        <div className="space-y-1">
          <h1 className="text-base font-bold text-zinc-900 dark:text-zinc-100">
            {STAFF_UI_TEXT.LOGIN_TITLE}
          </h1>
          <p className="text-xs text-zinc-500">{STAFF_UI_TEXT.LOGIN_SUBTITLE}</p>
        </div>

        <label className="block space-y-1">
          <span className="text-xs font-medium text-zinc-700 dark:text-zinc-300">
            {STAFF_UI_TEXT.USERNAME_LABEL}
          </span>
          <input
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            autoComplete="username"
            required
            className="w-full rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 px-3 py-2 text-sm text-zinc-900 dark:text-zinc-100 focus:outline-none focus:ring-1 focus:ring-blue-500"
          />
        </label>

        <label className="block space-y-1">
          <span className="text-xs font-medium text-zinc-700 dark:text-zinc-300">
            {STAFF_UI_TEXT.PASSWORD_LABEL}
          </span>
          <input
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="current-password"
            required
            className="w-full rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 px-3 py-2 text-sm text-zinc-900 dark:text-zinc-100 focus:outline-none focus:ring-1 focus:ring-blue-500"
          />
        </label>

        {error && (
          <p className="rounded-lg border border-red-500/20 bg-red-500/10 px-3 py-2 text-xs text-red-600 dark:text-red-400">
            {error}
          </p>
        )}

        <Button type="submit" disabled={isLoading} className="w-full">
          {isLoading ? STAFF_UI_TEXT.LOGGING_IN : STAFF_UI_TEXT.LOGIN_BUTTON}
        </Button>
      </form>
    </main>
  );
}
