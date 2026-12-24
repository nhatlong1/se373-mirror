import type { Metadata } from "next";
import Link from "next/link";
import React from "react";
import { AuroraBackground } from "@/components/ui/AuroraBackground";
import { BizCareIcon } from "@/components/ui/BizCareIcon";
import { buttonClasses } from "@/components/ui/Button";

export const metadata: Metadata = {
  title: "404 — Không tìm thấy trang",
};

export default function NotFound() {
  return (
    <AuroraBackground
      className="grid min-h-screen place-items-center px-4 py-10"
      contentClassName="w-full"
    >
      <main
        id="main-content"
        tabIndex={-1}
        className="mx-auto w-full max-w-md focus:outline-none"
      >
        <div className="rounded-xl border border-edgeHair bg-surface p-6 text-center shadow-card sm:p-8">
          <div className="mx-auto flex w-fit items-center gap-2.5">
            <BizCareIcon className="h-7 w-7 shrink-0" />
            <span className="text-base font-bold tracking-tight text-ink">
              BizCare
            </span>
          </div>

          <p className="mt-5 font-mono text-xs font-semibold uppercase tracking-wider text-accent-ink">
            404
          </p>
          <h1 className="mt-1 text-xl font-semibold tracking-tight text-ink">
            Không tìm thấy trang bạn yêu cầu
          </h1>
          <p className="mt-2 text-xs leading-relaxed text-ink-mute">
            Đường dẫn có thể đã thay đổi hoặc không tồn tại. Vui lòng chọn một
            trong các không gian làm việc bên dưới để tiếp tục.
          </p>

          <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
            <Link href="/portal" className={buttonClasses({ variant: "primary" })}>
              Cổng doanh nghiệp
            </Link>
            <Link
              href="/staff/inbox"
              className={buttonClasses({ variant: "outline" })}
            >
              Hộp thư hỗ trợ
            </Link>
          </div>
        </div>
      </main>
    </AuroraBackground>
  );
}
