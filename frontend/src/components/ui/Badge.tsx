import React from "react";

export function Badge({
  children,
  variant = "info",
  pulseDot = false,
}: {
  children: React.ReactNode;
  variant?: "success" | "warning" | "danger" | "info";
  /** Only use for genuinely in-progress states. */
  pulseDot?: boolean;
}) {
  const styles = {
    success: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/20",
    warning: "bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/20",
    danger: "bg-rose-500/10 text-rose-600 dark:text-rose-400 border-rose-500/20",
    info: "bg-indigo-500/10 text-indigo-600 dark:text-indigo-400 border-indigo-500/20",
  };
  const dotStyles = {
    success: "bg-emerald-500",
    warning: "bg-amber-500",
    danger: "bg-rose-500",
    info: "bg-indigo-500",
  };

  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium ${styles[variant]}`}>
      {pulseDot && (
        <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full motion-safe:animate-pulse ${dotStyles[variant]}`} />
      )}
      {children}
    </span>
  );
}
