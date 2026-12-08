import React from "react";
import { cn } from "@/utils";

/**
 * Shell canvas: one clean, solid surface (see `.bizcare-canvas` in
 * globals.css). Deliberately static — no grain, no gradient, no backdrop
 * layers, no `will-change` — so long panes scroll at display refresh rate.
 * Used by the Staff Inbox and StaffAuthGate; never by /widget, which must stay
 * transparent for iframe embedding.
 *
 * The name is kept for existing imports; the visual is now a normal product
 * canvas rather than an aurora.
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
        "bizcare-canvas relative min-h-screen w-full overflow-x-clip font-sans text-ink",
        className
      )}
    >
      <div className={cn("relative z-10", contentClassName)}>{children}</div>
    </div>
  );
}
