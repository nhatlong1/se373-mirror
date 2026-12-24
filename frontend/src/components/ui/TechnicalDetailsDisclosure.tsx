"use client";

import { ChevronDown } from "lucide-react";
import React, { useId, useState } from "react";
import { cn } from "@/utils";

export interface TechnicalDetailsDisclosureProps {
  /** Trigger button label. Defaults to "Chi tiết kỹ thuật". */
  label?: string;
  /** Whether the disclosure starts open. Always defaults to false. */
  defaultOpen?: boolean;
  /** Optional wrapper class name. */
  className?: string;
  /** Optional class name for the revealed content container. */
  contentClassName?: string;
  /** Diagnostic content revealed when expanded. */
  children: React.ReactNode;
}

/**
 * Reusable accessible disclosure control that folds technical diagnostics
 * (hashes, UUIDs, endpoints, raw JSON, retrieval tuning) out of default views
 * while keeping them one click or keypress away for engineers and support leads.
 */
export function TechnicalDetailsDisclosure({
  label = "Chi tiết kỹ thuật",
  defaultOpen = false,
  className,
  contentClassName,
  children,
}: TechnicalDetailsDisclosureProps) {
  const [open, setOpen] = useState(defaultOpen);
  const contentId = useId();

  return (
    <div className={cn("text-xs", className)}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={contentId}
        onClick={() => setOpen((prev) => !prev)}
        className="inline-flex cursor-pointer items-center gap-1 rounded py-0.5 text-[11px] font-medium text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:text-ink bizcare-focus"
      >
        <ChevronDown
          className={cn(
            "h-3.5 w-3.5 shrink-0 motion-safe:transition-transform motion-safe:duration-150",
            open ? "rotate-180" : "-rotate-90"
          )}
          strokeWidth={2}
          aria-hidden="true"
        />
        <span>{label}</span>
      </button>

      {open && (
        <div
          id={contentId}
          className={cn(
            "mt-2 rounded-lg border border-edgeHair bg-surface-subtle p-3 text-[11px] text-ink-soft",
            contentClassName
          )}
        >
          {children}
        </div>
      )}
    </div>
  );
}
