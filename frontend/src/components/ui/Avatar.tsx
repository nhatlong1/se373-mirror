import React from "react";

export function Avatar({
  name,
  isAgent = false,
}: {
  name?: string;
  isAgent?: boolean;
}) {
  return (
    <div
      className={`w-8 h-8 rounded-full flex items-center justify-center text-xs font-bold text-white shadow-sm ${
        isAgent ? "bg-gradient-to-tr from-blue-600 to-indigo-600" : "bg-zinc-700"
      }`}
    >
      {isAgent ? "🤖" : name ? name.charAt(0).toUpperCase() : "👤"}
    </div>
  );
}
