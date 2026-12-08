import { Bot, User } from "lucide-react";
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
        <Bot className={ICON_CLASS[size]} strokeWidth={2} aria-hidden="true" />
      ) : initials ? (
        <span>{initials}</span>
      ) : (
        <User className={ICON_CLASS[size]} strokeWidth={2} aria-hidden="true" />
      )}
    </div>
  );
}
