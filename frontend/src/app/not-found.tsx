import React from "react";

export default function NotFound() {
  return (
    <div className="w-full h-screen flex flex-col items-center justify-center p-4 text-center">
      <h2 className="text-xl font-bold text-zinc-800 dark:text-zinc-200">
        404 — Widget Route Not Found
      </h2>
      <p className="text-xs text-zinc-500 mt-2">
        Please check your workspace_id or widget embedding parameters.
      </p>
    </div>
  );
}
