import React from "react";

interface EmptyStateProps {
  title: string;
  hint?: string;
  action?: React.ReactNode;
  className?: string;
}

/** Friendly empty state: inline SVG illustration + title + hint + optional CTA. */
export function EmptyState({ title, hint, action, className = "" }: EmptyStateProps) {
  return (
    <div className={`flex flex-col items-center justify-center px-6 py-12 text-center ${className}`}>
      <svg
        aria-hidden="true"
        viewBox="0 0 120 96"
        fill="none"
        className="mb-4 h-24 w-28 text-indigo-400/70 dark:text-indigo-300/60"
      >
        <rect x="18" y="20" width="84" height="58" rx="12" className="stroke-current" strokeWidth="2" opacity="0.7" />
        <path d="M34 38h52M34 50h38M34 62h24" className="stroke-current" strokeWidth="3" strokeLinecap="round" opacity="0.45" />
        <circle cx="96" cy="22" r="10" className="fill-indigo-500/10 stroke-current" strokeWidth="2" />
        <path d="M92 22h8M96 18v8" className="stroke-current" strokeWidth="2" strokeLinecap="round" />
      </svg>
      <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">{title}</p>
      {hint && (
        <p className="mt-1 max-w-md text-xs leading-relaxed text-slate-600 dark:text-slate-400">{hint}</p>
      )}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
