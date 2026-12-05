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
  onNotify?: (tone: "success" | "error", message: string) => void;
}

/**
 * Top bar of the Staff Inbox: workspace context on the left, account on the
 * right. Height is locked to 56px (`h-14`) to match the Portal top bar, and
 * the bar is a solid opaque surface so nothing bleeds through on scroll.
 */
export function WorkspaceSwitcher({
  currentWorkspace,
  workspaces,
  user,
  onWorkspaceChange,
  onLogout,
  onNotify,
}: WorkspaceSwitcherProps) {
  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-4 border-b border-edgeHair bg-surface px-5 sm:px-6">
      <div className="flex min-w-0 items-center gap-4">
        <div className="flex min-w-0 shrink-0 items-center gap-2.5">
          <svg
            aria-hidden="true"
            viewBox="0 0 24 24"
            fill="none"
            className="h-5 w-5 shrink-0 text-accent"
          >
            {/* A sprig: stem + two leaves, echoing the BizCare mark. */}
            <path
              d="M12 21V8m0 0c0-2.5 2-4.5 4.5-4.5 0 2.5-2 4.5-4.5 4.5Zm0 4c-2.2 0-4-1.8-4-4 2.2 0 4 1.8 4 4Z"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          <span className="text-[15px] font-semibold tracking-tight text-ink">BizCare</span>
          <span className="h-4 w-px bg-edgeHair" aria-hidden="true" />
          <span className="text-[13px] font-medium text-ink-soft">Hộp thư hỗ trợ</span>
        </div>

        <span className="hidden h-4 w-px bg-edgeHair md:block" aria-hidden="true" />

        <div className="flex min-w-0 items-center gap-2.5">
          <span className="hidden shrink-0 text-xs text-ink-mute lg:inline">Không gian</span>
          {workspaces.length > 1 ? (
            <label className="relative min-w-0">
              <span className="sr-only">Chọn không gian làm việc</span>
              <select
                value={currentWorkspace}
                onChange={(event) => onWorkspaceChange(event.target.value)}
                className="h-8 max-w-[14rem] cursor-pointer appearance-none rounded-lg border border-edgeHair bg-surface-subtle/60 py-1 pl-2.5 pr-8 text-[13px] font-medium text-ink hover:border-edgeStrong hover:bg-surface-subtle focus-visible:border-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/30"
              >
                {workspaces.map((ws) => (
                  <option key={ws.workspace_id} value={ws.workspace_id}>
                    {ws.name}
                  </option>
                ))}
              </select>
              <svg
                aria-hidden="true"
                viewBox="0 0 20 20"
                fill="none"
                className="pointer-events-none absolute right-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-mute"
              >
                <path
                  d="m6 8 4 4 4-4"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </label>
          ) : (
            <span className="truncate text-[13px] font-medium text-ink">
              {workspaces.find((ws) => ws.workspace_id === currentWorkspace)?.name ?? "—"}
            </span>
          )}
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-3">
        <AccountPopover user={user} onLogout={onLogout} onNotify={onNotify} />
      </div>
    </header>
  );
}
