import React from "react";

export default function NotFound() {
  return (
    <div className="w-full h-screen flex flex-col items-center justify-center p-4 text-center">
      <h2 className="text-xl font-bold text-zinc-800 dark:text-zinc-200">
        404 — Không tìm thấy trang widget
      </h2>
      <p className="text-xs text-zinc-500 mt-2">
        Vui lòng kiểm tra workspace_id hoặc mã nhúng widget.
      </p>
    </div>
  );
}
