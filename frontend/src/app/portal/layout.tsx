import type { Metadata } from "next";
import React from "react";

export const metadata: Metadata = {
  title: "Cổng doanh nghiệp",
  description: "Quản lý kho tri thức, cấu hình trợ lý AI và kênh chăm sóc khách hàng trên BizCare",
};

/**
 * The root layout is tuned for the iframe widget (body overflow-hidden, transparent).
 * The portal is a normal page: give it its own scroll container (frontend/AGENTS.md §6).
 *
 * `bizcare-scroll` installs the theme-matched slim scrollbar and
 * `overscroll-behavior: contain`, so a long dashboard never chains its
 * overscroll into the page behind it. Nothing above this pane uses
 * `backdrop-filter`, so Chromium keeps the layer on the fast scroll path.
 */
export default function PortalLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="bizcare-scroll h-screen overflow-y-auto overscroll-y-contain [scrollbar-gutter:stable]">
      {children}
    </div>
  );
}
