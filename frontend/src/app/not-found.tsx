import type { Metadata } from "next";
import React from "react";

export const metadata: Metadata = {
  title: "404 — Không tìm thấy trang",
};

export default function NotFound() {
  return (
    <main
      id="main-content"
      tabIndex={-1}
      className="bizcare-canvas w-full h-screen flex flex-col items-center justify-center p-4 text-center focus:outline-none"
    >
      <h1 className="text-xl font-bold text-ink">
        404 — Không tìm thấy trang widget
      </h1>
      <p className="text-xs text-ink-mute mt-2">
        Vui lòng kiểm tra mã nhúng widget hoặc đường dẫn.
      </p>
    </main>
  );
}
