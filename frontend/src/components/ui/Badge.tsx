import React from "react";

export function Badge({
  children,
  variant = "info",
  pulseDot = false,
}: {
  children: React.ReactNode;
  variant?: "success" | "warning" | "danger" | "info" | "neutral";
  /** Only use for genuinely in-progress states. */
  pulseDot?: boolean;
}) {
  // Status colours are high-contrast semantic inks on a 10% wash.
  const styles = {
    success: "border-status-success/30 bg-status-success/10 text-status-success",
    warning: "border-status-high/30 bg-status-high/10 text-status-high",
    danger: "border-status-urgent/30 bg-status-urgent/10 text-status-urgent",
    info: "border-status-info/30 bg-status-info/10 text-status-info",
    neutral: "border-edgeHair bg-surface-subtle text-ink-soft",
  };
  const dotStyles = {
    success: "bg-status-success",
    warning: "bg-status-high",
    danger: "bg-status-urgent",
    info: "bg-status-info",
    neutral: "bg-ink-mute",
  };

  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md border px-1.5 py-0.5 text-[11px] font-medium leading-4 ${styles[variant]}`}
    >
      {pulseDot && (
        <span
          aria-hidden="true"
          className={`h-1.5 w-1.5 shrink-0 rounded-full motion-safe:animate-pulse ${dotStyles[variant]}`}
        />
      )}
      {children}
    </span>
  );
}
