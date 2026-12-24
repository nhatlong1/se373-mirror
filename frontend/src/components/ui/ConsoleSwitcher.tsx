"use client";

import React from "react";
import Link from "next/link";
import { UserRole } from "@/types/auth";
import { cn } from "@/utils";

export type ConsoleId = "portal" | "staff";

export interface ConsoleSwitcherProps {
  activeConsole: ConsoleId;
  userRole?: UserRole | null;
  className?: string;
}

const CONSOLES: { id: ConsoleId; href: string; label: string }[] = [
  { id: "portal", href: "/portal", label: "Cổng doanh nghiệp" },
  { id: "staff", href: "/staff/inbox", label: "Hộp thư hỗ trợ" },
];

/**
 * Role-aware segmented console switcher shared by Portal and Staff Inbox top bars.
 * Shown only to `owner` accounts so they can switch between `/portal` and `/staff/inbox`
 * in one click; hidden for `staff` and unauthenticated users.
 */
export function ConsoleSwitcher({
  activeConsole,
  userRole,
  className,
}: ConsoleSwitcherProps) {
  if (userRole !== "owner") {
    return null;
  }

  return (
    <nav
      aria-label="Chuyển đổi không gian làm việc"
      className={cn(
        "inline-flex shrink-0 items-center gap-1 rounded-lg bg-surface-subtle p-1",
        className
      )}
    >
      {CONSOLES.map((item) => {
        const isActive = item.id === activeConsole;
        return (
          <Link
            key={item.id}
            href={item.href}
            aria-current={isActive ? "page" : undefined}
            className={cn(
              "inline-flex min-h-6 items-center whitespace-nowrap rounded-md px-3 py-1 text-xs font-medium bizcare-focus motion-safe:transition-colors motion-safe:duration-150",
              isActive
                ? "bg-surface text-accent-ink shadow-lift"
                : "text-ink-soft hover:text-ink"
            )}
          >
            {item.label}
          </Link>
        );
      })}
    </nav>
  );
}
