"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { cn } from "@/utils";

export interface SlidingTabItem<T extends string> {
  id: T;
  label: React.ReactNode;
}

interface SlidingTabsProps<T extends string> {
  tabs: ReadonlyArray<SlidingTabItem<T>>;
  activeId: T;
  onChange: (id: T) => void;
  ariaLabel: string;
  className?: string;
}

/**
 * Tab list with a measured sliding underline and roving tab focus
 * (ArrowLeft / ArrowRight / Home / End).
 */
export function SlidingTabs<T extends string>({
  tabs,
  activeId,
  onChange,
  ariaLabel,
  className,
}: SlidingTabsProps<T>) {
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
        className="no-scrollbar relative flex items-center gap-1 overflow-x-auto"
      >
        {tabs.map((tab) => {
          const selected = tab.id === activeId;
          return (
            <button
              key={tab.id}
              ref={(node) => {
                buttonRefs.current[tab.id] = node;
              }}
              type="button"
              role="tab"
              aria-selected={selected}
              tabIndex={selected ? 0 : -1}
              onClick={() => onChange(tab.id)}
              className={cn(
                "relative z-10 shrink-0 cursor-pointer whitespace-nowrap rounded-lg px-3 py-2 text-xs font-semibold",
                "motion-safe:transition-colors motion-safe:duration-150",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80",
                selected
                  ? "text-indigo-700 dark:text-indigo-300"
                  : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100"
              )}
            >
              {tab.label}
            </button>
          );
        })}
        <span
          aria-hidden="true"
          className={cn(
            "pointer-events-none absolute bottom-0 z-0 h-0.5 rounded-full bg-gradient-to-r from-indigo-500 to-violet-500",
            "motion-safe:transition-[left,width,opacity] motion-safe:duration-200 motion-safe:ease-out",
            indicator.ready ? "opacity-100" : "opacity-0"
          )}
          style={{ left: indicator.left, width: indicator.width }}
        />
      </div>
    </div>
  );
}
