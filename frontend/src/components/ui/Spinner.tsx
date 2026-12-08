import React from "react";

export function Spinner({ size = "md" }: { size?: "sm" | "md" | "lg" }) {
  const sizes = {
    sm: "w-4 h-4 border-2",
    md: "w-6 h-6 border-2",
    lg: "w-8 h-8 border-[3px]",
  };

  return (
    <div
      className={`animate-spin rounded-full border-indigo-500 border-t-transparent motion-reduce:animate-none ${sizes[size]}`}
      role="status"
      aria-label="Loading"
    />
  );
}
