"use client";

import React from "react";
import { User, WorkspaceInfo } from "@/types/auth";
import { AccountPopover } from "@/components/auth/AccountPopover";

interface WorkspaceSwitcherProps {
  currentWorkspace: string;
  workspaces: WorkspaceInfo[];
  user: User;
  onWorkspaceChange: (ws: string) => void;
  onLogout: () => void | Promise<void>;
  isMockMode: boolean;
  onToggleMockMode: (mock: boolean) => void;
  onNotify?: (tone: "success" | "error", message: string) => void;
}

export function WorkspaceSwitcher({
  currentWorkspace,
  workspaces,
  user,
  onWorkspaceChange,
  onLogout,
  isMockMode,
  onToggleMockMode,
  onNotify,
}: WorkspaceSwitcherProps) {
  return (
    <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-900/[0.08] bg-white/70 px-4 py-3 backdrop-blur-xl dark:border-white/[0.08] dark:bg-ink-900/70">
      <div className="flex items-center gap-2">
        <span className="text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-400">
          Doanh nghiệp (Tenant):
        </span>
        <div className="flex rounded-xl border border-slate-900/[0.08] bg-slate-900/[0.03] p-0.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
          {workspaces.map((ws) => {
            const active = ws.workspace_id === currentWorkspace;
            return (
              <button
                key={ws.workspace_id}
                type="button"
                onClick={() => onWorkspaceChange(ws.workspace_id)}
                className={`flex cursor-pointer items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium motion-safe:transition-colors motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 ${
                  active
                    ? "bg-white text-indigo-700 shadow-sm dark:bg-ink-850 dark:text-indigo-300"
                    : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                }`}
              >
                <span>{ws.name}</span>
              </button>
            );
          })}
        </div>
      </div>

      <div className="flex items-center gap-2.5">
        <label className="flex cursor-pointer select-none items-center gap-2">
          <input
            type="checkbox"
            checked={isMockMode}
            onChange={(e) => onToggleMockMode(e.target.checked)}
            className="h-3.5 w-3.5 cursor-pointer rounded border-slate-300 text-indigo-600 focus:ring-indigo-500 dark:border-slate-600"
          />
          <span className="text-xs font-medium text-slate-600 dark:text-slate-300">
            Dữ liệu Mock (Demo)
          </span>
        </label>
        {isMockMode ? (
          <span className="rounded border border-amber-500/20 bg-amber-500/10 px-2 py-0.5 text-[11px] font-semibold text-amber-600 dark:text-amber-400">
            Mock Mode
          </span>
        ) : (
          <span className="rounded border border-emerald-500/20 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-semibold text-emerald-600 dark:text-emerald-400">
            Live API
          </span>
        )}
        <span className="hidden text-xs text-slate-600 dark:text-slate-400 sm:inline">
          {user.full_name || user.username} · {user.role.toUpperCase()}
        </span>
        <AccountPopover user={user} onLogout={onLogout} onNotify={onNotify} />
      </div>
    </header>
  );
}
