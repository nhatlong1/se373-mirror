import React from "react";
import { cn } from "@/utils";

const SIZE_CLASS = {
  sm: "h-6 w-6 text-[10px]",
  md: "h-8 w-8 text-xs",
} as const;

const ICON_CLASS = {
  sm: "h-3.5 w-3.5",
  md: "h-4 w-4",
} as const;

export function Avatar({
  name,
  isAgent = false,
  size = "md",
  className,
}: {
  name?: string;
  isAgent?: boolean;
  size?: "sm" | "md";
  className?: string;
}) {
  const initials = (name || "")
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part.charAt(0).toUpperCase())
    .join("");

  return (
    <div
      aria-hidden="true"
      className={cn(
        "flex shrink-0 items-center justify-center overflow-hidden rounded-full font-semibold ring-1 ring-inset",
        SIZE_CLASS[size],
        isAgent
          ? "bg-accent text-[color:var(--on-accent)] ring-accent/40"
          : "bg-accent-soft text-accent-ink ring-accent/25",
        className
      )}
    >
      {isAgent ? (
        <svg
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
          className={ICON_CLASS[size]}
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"
          />
        </svg>
      ) : initials ? (
        <span>{initials}</span>
      ) : (
        <svg
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
          className={ICON_CLASS[size]}
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M15.75 6a3.75 3.75 0 11-7.5 0 3.75 3.75 0 017.5 0zM4.5 20.25a7.5 7.5 0 0115 0v.75H4.5v-.75z"
          />
        </svg>
      )}
    </div>
  );
}
