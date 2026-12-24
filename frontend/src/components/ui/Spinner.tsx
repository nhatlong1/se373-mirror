import React from "react";
import { UI_LABELS } from "@/config/constants";
import { cn } from "@/utils";

export interface SpinnerProps {
  size?: "sm" | "md" | "lg";
  /** Accessible status label announced by screen readers when not decorative. */
  label?: string;
  /** Set true when adjacent visible text already describes the loading state. */
  decorative?: boolean;
  className?: string;
}

const SIZES: Record<"sm" | "md" | "lg", string> = {
  sm: "w-4 h-4 border-2",
  md: "w-6 h-6 border-2",
  lg: "w-8 h-8 border-[3px]",
};

export function Spinner({
  size = "md",
  label = UI_LABELS.LOADING,
  decorative = false,
  className,
}: SpinnerProps) {
  const classes = cn(
    "animate-spin rounded-full border-indigo-500 border-t-transparent motion-reduce:animate-none",
    SIZES[size],
    className
  );

  if (decorative) {
    return <div className={classes} aria-hidden="true" />;
  }

  return <div className={classes} role="status" aria-label={label} />;
}
