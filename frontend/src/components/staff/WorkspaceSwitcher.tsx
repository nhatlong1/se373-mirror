"use client";

import React from "react";

interface WorkspaceSwitcherProps {
  currentWorkspace: string;
  onWorkspaceChange: (ws: string) => void;
  isMockMode: boolean;
  onToggleMockMode: (mock: boolean) => void;
}

const WORKSPACES = [
  { id: "moc-mien-florist", name: "Mộc Miên Florist", type: "Tiệm hoa tươi" },
  { id: "iron-viet-fitness", name: "Iron Việt Fitness", type: "Phòng tập Gym" },
];

export function WorkspaceSwitcher({
  currentWorkspace,
  onWorkspaceChange,
  isMockMode,
  onToggleMockMode,
}: WorkspaceSwitcherProps) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 bg-white dark:bg-zinc-900 border-b border-zinc-200 dark:border-zinc-800">
      <div className="flex items-center gap-2">
        <span className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
          Doanh nghiệp (Tenant):
        </span>
        <div className="flex rounded-lg bg-zinc-100 dark:bg-zinc-800 p-0.5 border border-zinc-200 dark:border-zinc-700">
          {WORKSPACES.map((ws) => {
            const active = ws.id === currentWorkspace;
            return (
              <button
                key={ws.id}
                onClick={() => onWorkspaceChange(ws.id)}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium transition-all ${
                  active
                    ? "bg-white dark:bg-zinc-700 text-blue-600 dark:text-blue-400 shadow-sm"
                    : "text-zinc-600 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-zinc-200"
                }`}
              >
                <span>{ws.name}</span>
                <span className="text-[10px] text-zinc-400 dark:text-zinc-500">
                  ({ws.type})
                </span>
              </button>
            );
          })}
        </div>
      </div>

      <div className="flex items-center gap-3">
        <label className="flex items-center gap-2 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={isMockMode}
            onChange={(e) => onToggleMockMode(e.target.checked)}
            className="w-3.5 h-3.5 rounded text-blue-600 focus:ring-blue-500 border-zinc-300 dark:border-zinc-600"
          />
          <span className="text-xs font-medium text-zinc-600 dark:text-zinc-300">
            Dữ liệu Mock (Demo 01/11)
          </span>
        </label>
        {isMockMode ? (
          <span className="px-2 py-0.5 rounded text-[11px] font-semibold bg-amber-500/10 text-amber-600 dark:text-amber-400 border border-amber-500/20">
            Mock Mode
          </span>
        ) : (
          <span className="px-2 py-0.5 rounded text-[11px] font-semibold bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/20">
            Live API
          </span>
        )}
      </div>
    </div>
  );
}

