import React from "react";

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "outline" | "ghost" | "danger";
  size?: "sm" | "md" | "lg";
}

export function Button({
  children,
  className = "",
  variant = "primary",
  size = "md",
  ...props
}: ButtonProps) {
  const baseStyles =
    "inline-flex items-center justify-center font-medium rounded-xl cursor-pointer " +
    "motion-safe:transition-[box-shadow,opacity,background-color,border-color,color] motion-safe:duration-200 " +
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 " +
    "disabled:opacity-50 disabled:cursor-not-allowed";
  const variants = {
    primary:
      "bg-gradient-to-r from-indigo-500 to-violet-500 text-white font-semibold hover:shadow-glow",
    secondary: "bg-slate-800 hover:bg-slate-700 text-white",
    outline:
      "border border-slate-300 dark:border-white/15 text-slate-800 dark:text-slate-200 hover:bg-slate-900/5 dark:hover:bg-white/5",
    ghost:
      "text-slate-600 dark:text-slate-300 hover:bg-slate-900/5 dark:hover:bg-white/10",
    danger:
      "bg-rose-500/10 hover:bg-rose-500/20 text-rose-600 dark:text-rose-400 border border-rose-500/25",
  };
  const sizes = {
    sm: "px-2.5 py-1 text-xs",
    md: "px-3.5 py-2 text-sm",
    lg: "px-4 py-2.5 text-base",
  };

  return (
    <button
      className={`${baseStyles} ${variants[variant]} ${sizes[size]} ${className}`}
      {...props}
    >
      {children}
    </button>
  );
}
