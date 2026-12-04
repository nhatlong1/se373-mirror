import React from "react";
import { cn } from "@/utils";

/**
 * Warm-paper (light) / ink (dark) canvas with a soft indigo-violet aurora.
 * Used only by the Portal, Staff Inbox and StaffAuthGate — never by /widget,
 * which must stay transparent for iframe embedding.
 */
export function AuroraBackground({
  children,
  className,
  contentClassName,
}: {
  children: React.ReactNode;
  className?: string;
  contentClassName?: string;
}) {
  return (
    <div
      className={cn(
        "relative min-h-screen w-full overflow-hidden bg-paper-50 text-slate-900 dark:bg-ink-950 dark:text-slate-100",
        className
      )}
    >
      <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
        <div className="aurora-bg absolute -inset-[30%] opacity-90" />
        <div className="absolute inset-0 bg-gradient-to-b from-white/40 via-transparent to-white/30 dark:from-ink-950/30 dark:via-transparent dark:to-ink-950/50" />
      </div>
      <div className={cn("relative z-10", contentClassName)}>{children}</div>
    </div>
  );
}
