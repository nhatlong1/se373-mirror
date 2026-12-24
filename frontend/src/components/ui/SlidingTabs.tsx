"use client";

import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { cn } from "@/utils";

export interface SlidingTabItem<T extends string> {
  id: T;
  label: React.ReactNode;
}

export function getSlidingTabId(prefix: string, tabId: string): string {
  return `${prefix}-tab-${tabId}`;
}

export function getSlidingTabPanelId(prefix: string, tabId: string): string {
  return `${prefix}-panel-${tabId}`;
}

interface SlidingTabsProps<T extends string> {
  tabs: ReadonlyArray<SlidingTabItem<T>>;
  activeId: T;
  onChange: (id: T) => void;
  ariaLabel: string;
  idPrefix?: string;
  className?: string;
}

/**
 * Tab list with a measured sliding underline and roving tab focus
 * (ArrowLeft / ArrowRight / Home / End). The underline is a single pine rule
 * that travels between labels; the labels themselves carry no pill or fill.
 */
export function SlidingTabs<T extends string>({
  tabs,
  activeId,
  onChange,
  ariaLabel,
  idPrefix,
  className,
}: SlidingTabsProps<T>) {
  const generatedId = useId();
  const prefix = idPrefix ?? generatedId;
  const listRef = useRef<HTMLDivElement | null>(null);
  const buttonRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const [indicator, setIndicator] = useState({ left: 0, width: 0, ready: false });

  const measure = useCallback(() => {
    const node = buttonRefs.current[activeId];
    if (!node) {
      setIndicator((prev) => ({ ...prev, ready: false }));
      return;
    }
    setIndicator({ left: node.offsetLeft, width: node.offsetWidth, ready: true });
  }, [activeId]);

  useEffect(() => {
    measure();
    const list = listRef.current;
    if (!list) return;
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", measure);
      return () => window.removeEventListener("resize", measure);
    }
    const observer = new ResizeObserver(measure);
    observer.observe(list);
    return () => observer.disconnect();
  }, [measure]);

  // Re-measure when the tab labels change shape (e.g. a live pending badge
  // appearing on one tab widens it and shifts its neighbours). Callers should
  // memoize dynamic `tabs` arrays so this does not fire on every render.
  useEffect(() => {
    measure();
  }, [measure, tabs]);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const currentIndex = tabs.findIndex((tab) => tab.id === activeId);
    let nextIndex = currentIndex;
    if (event.key === "ArrowRight") {
      nextIndex = (currentIndex + 1) % tabs.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (currentIndex - 1 + tabs.length) % tabs.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = tabs.length - 1;
    } else {
      return;
    }
    event.preventDefault();
    const target = tabs[nextIndex];
    if (!target) return;
    onChange(target.id);
    buttonRefs.current[target.id]?.focus();
  };

  return (
    <div className={cn("relative", className)}>
      <div
        ref={listRef}
        role="tablist"
        aria-label={ariaLabel}
        aria-orientation="horizontal"
        onKeyDown={handleKeyDown}
        className="no-scrollbar relative flex items-center gap-6 overflow-x-auto"
      >
        {tabs.map((tab) => {
          const selected = tab.id === activeId;
          return (
            <button
              key={tab.id}
              id={getSlidingTabId(prefix, tab.id)}
              ref={(node) => {
                buttonRefs.current[tab.id] = node;
              }}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={getSlidingTabPanelId(prefix, tab.id)}
              tabIndex={selected ? 0 : -1}
              onClick={() => onChange(tab.id)}
              className={cn(
                "relative z-10 shrink-0 cursor-pointer whitespace-nowrap py-3 text-[13px] tracking-tight",
                "motion-safe:transition-colors motion-safe:duration-150",
                "focus-visible:outline-none focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-accent/40",
                selected
                  ? "font-semibold text-ink"
                  : "font-medium text-ink-soft hover:text-ink"
              )}
            >
              {tab.label}
            </button>
          );
        })}
        <span
          aria-hidden="true"
          className={cn(
            "pointer-events-none absolute bottom-0 z-20 h-[2px] rounded-t-full bg-accent",
            "motion-safe:transition-[left,width,opacity] motion-safe:duration-300 motion-safe:ease-out",
            indicator.ready ? "opacity-100" : "opacity-0"
          )}
          style={{ left: indicator.left, width: indicator.width }}
        />
      </div>
    </div>
  );
}
