import { FileText } from "lucide-react";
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
      <FileText className="mb-5 h-16 w-16 text-ink-mute/70" aria-hidden="true" />
      <p className="text-sm font-medium text-ink">{title}</p>
      {hint && (
        <p className="mt-1.5 max-w-sm text-xs leading-relaxed text-ink-soft">{hint}</p>
      )}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
