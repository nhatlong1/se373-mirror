import React from "react";

export default function NotFound() {
  return (
    <div className="bizcare-canvas w-full h-screen flex flex-col items-center justify-center p-4 text-center">
      <h2 className="text-xl font-bold text-ink">
        404 — Không tìm thấy trang widget
      </h2>
      <p className="text-xs text-ink-mute mt-2">
        Vui lòng kiểm tra mã nhúng widget hoặc đường dẫn.
      </p>
    </div>
  );
}
