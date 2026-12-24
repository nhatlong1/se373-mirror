import React from "react";

export type ButtonVariant = "primary" | "secondary" | "outline" | "ghost" | "danger";
export type ButtonSize = "sm" | "md" | "lg";

export interface ButtonStyleOptions {
  variant?: ButtonVariant;
  size?: ButtonSize;
  className?: string;
}

const BASE_STYLES =
  "inline-flex items-center justify-center gap-1.5 rounded-lg font-medium cursor-pointer " +
  "motion-safe:transition-[background-color,border-color,color,box-shadow,opacity] motion-safe:duration-150 " +
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40 focus-visible:ring-offset-2 focus-visible:ring-offset-surface " +
  "disabled:opacity-40 disabled:cursor-not-allowed disabled:saturate-0";

const VARIANTS: Record<ButtonVariant, string> = {
  primary:
    "bg-accent text-[color:var(--on-accent)] font-semibold hover:bg-accent-hover shadow-[inset_0_1px_0_rgba(255,255,255,0.10)]",
  secondary:
    "bg-ink text-surface hover:bg-ink/90",
  outline:
    "border border-edgeHair bg-surface text-ink hover:border-edgeStrong hover:bg-surface-subtle",
  ghost:
    "text-ink-soft hover:bg-surface-subtle hover:text-ink",
  danger:
    "border border-status-urgent/25 bg-status-urgent/[0.06] text-status-urgent hover:bg-status-urgent/[0.12]",
};

const SIZES: Record<ButtonSize, string> = {
  sm: "px-2.5 py-1 text-xs",
  md: "px-3.5 py-2 text-sm",
  lg: "px-4 py-2.5 text-sm",
};

export function buttonClasses({
  variant = "primary",
  size = "md",
  className = "",
}: ButtonStyleOptions = {}): string {
  return `${BASE_STYLES} ${VARIANTS[variant]} ${SIZES[size]} ${className}`.trim();
}

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

export function Button({
  children,
  className = "",
  variant = "primary",
  size = "md",
  type = "button",
  ...props
}: ButtonProps) {
  return (
    <button
      type={type}
      className={buttonClasses({ variant, size, className })}
      {...props}
    >
      {children}
    </button>
  );
}
