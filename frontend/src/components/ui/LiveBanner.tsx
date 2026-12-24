import React from "react";
import { cn } from "@/utils";

export type LiveBannerTone = "error" | "success" | "info" | "warning";

const TONE_STYLES: Record<LiveBannerTone, string> = {
  error:
    "rounded-lg border border-status-urgent/30 bg-status-urgent/[0.08] p-3 text-xs text-status-urgent",
  success:
    "rounded-lg border border-status-success/30 bg-status-success/10 p-3 text-xs text-status-success",
  warning:
    "rounded-lg border border-status-high/30 bg-status-high/10 p-3 text-xs text-status-high",
  info:
    "rounded-lg border border-edgeHair bg-surface-subtle p-3 text-xs text-ink-soft",
};

export interface LiveBannerProps extends React.HTMLAttributes<HTMLDivElement> {
  tone: LiveBannerTone;
  /** Skip default banner padding/border/color styles when the caller supplies its own layout classes. */
  unstyled?: boolean;
  children: React.ReactNode;
}

/**
 * Shared accessible live-region banner for inline status and error feedback.
 * Errors expose `role="alert"` (ARIA19); non-error tones expose `role="status"`
 * with `aria-live="polite"` (ARIA22 / G199).
 */
export function LiveBanner({
  tone,
  unstyled = false,
  className,
  children,
  "aria-atomic": ariaAtomic,
  ...rest
}: LiveBannerProps) {
  const isError = tone === "error";

  return (
    <div
      role={isError ? "alert" : "status"}
      aria-live={isError ? undefined : "polite"}
      aria-atomic={ariaAtomic ?? "true"}
      className={cn(unstyled ? undefined : TONE_STYLES[tone], className)}
      {...rest}
    >
      {children}
    </div>
  );
}
