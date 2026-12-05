import React from "react";
import { cn } from "@/utils";

interface EmptyStateProps {
  title: string;
  hint?: string;
  action?: React.ReactNode;
  className?: string;
}

/**
 * Friendly empty state: a quiet line drawing + title + hint + optional CTA.
 * Drawn in ink with a single accent mark, not a tinted illustration.
 */
export function EmptyState({ title, hint, action, className = "" }: EmptyStateProps) {
  return (
    <div className={cn("flex flex-col items-center justify-center px-6 py-12 text-center", className)}>
      <svg
        aria-hidden="true"
        viewBox="0 0 120 96"
        fill="none"
        className="mb-5 h-20 w-24 text-ink-mute/70"
      >
        <path
          d="M18 30a8 8 0 0 1 8-8h42l16 16v36a8 8 0 0 1-8 8H26a8 8 0 0 1-8-8V30Z"
          className="stroke-current"
          strokeWidth="1.5"
          strokeLinejoin="round"
        />
        <path d="M68 22v12a4 4 0 0 0 4 4h12" className="stroke-current" strokeWidth="1.5" strokeLinejoin="round" />
        <path
          d="M34 52h40M34 63h28"
          className="stroke-current"
          strokeWidth="1.5"
          strokeLinecap="round"
          opacity="0.55"
        />
        <circle cx="92" cy="24" r="9" className="fill-accent-soft stroke-accent/60" strokeWidth="1.5" />
        <path d="M88 24h8M92 20v8" className="stroke-accent" strokeWidth="1.5" strokeLinecap="round" />
      </svg>
      <p className="text-sm font-medium text-ink">{title}</p>
      {hint && (
        <p className="mt-1.5 max-w-sm text-xs leading-relaxed text-ink-soft">{hint}</p>
      )}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
