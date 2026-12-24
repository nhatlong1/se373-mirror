import React from "react";
import { cn } from "@/utils";

export interface SrLiveRegionProps {
  /** Message to announce; pass empty string or nullish when idle while keeping the node mounted. */
  message: string | null | undefined;
  /** Live-region politeness level. Defaults to "polite". */
  politeness?: "polite" | "assertive";
  /** Whether assistive technologies should announce the entire region on change. Defaults to true. */
  atomic?: boolean;
  className?: string;
}

/**
 * Visually hidden live region that stays mounted in the DOM so screen readers
 * reliably announce transient copy confirmations and skeleton loading states.
 */
export function SrLiveRegion({
  message,
  politeness = "polite",
  atomic = true,
  className,
}: SrLiveRegionProps) {
  return (
    <span
      role={politeness === "assertive" ? "alert" : "status"}
      aria-live={politeness}
      aria-atomic={atomic ? "true" : "false"}
      className={cn("sr-only", className)}
    >
      {message ?? ""}
    </span>
  );
}
