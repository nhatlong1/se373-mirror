import React from "react";

const shimmerBase =
  "rounded-lg bg-[linear-gradient(110deg,rgba(15,23,42,0.06)_8%,rgba(15,23,42,0.13)_18%,rgba(15,23,42,0.06)_33%)] " +
  "dark:bg-[linear-gradient(110deg,rgba(248,250,252,0.06)_8%,rgba(248,250,252,0.13)_18%,rgba(248,250,252,0.06)_33%)] " +
  "bg-[length:200%_100%] motion-safe:animate-shimmer";

/** A single shimmering placeholder line. */
export function SkeletonLine({ className = "" }: { className?: string }) {
  return <div aria-hidden="true" className={`${shimmerBase} h-3 ${className}`} />;
}

/** A card-shaped skeleton used while a list or detail pane loads. */
export function SkeletonCard({ className = "" }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={`rounded-2xl border border-slate-900/[0.06] bg-white/60 p-4 dark:border-white/[0.06] dark:bg-ink-900/50 ${className}`}
    >
      <div className="flex items-center gap-3">
        <div className={`${shimmerBase} h-9 w-9 rounded-full`} />
        <div className="min-w-0 flex-1 space-y-2">
          <SkeletonLine className="w-1/3" />
          <SkeletonLine className="w-2/3" />
        </div>
      </div>
      <div className="mt-4 space-y-2">
        <SkeletonLine className="w-full" />
        <SkeletonLine className="w-5/6" />
        <SkeletonLine className="w-2/3" />
      </div>
    </div>
  );
}
