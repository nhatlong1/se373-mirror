"use client";

import React, { useEffect, useSyncExternalStore } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, Building2, Inbox } from "lucide-react";
import { AuroraBackground } from "@/components/ui/AuroraBackground";
import { BizCareIcon } from "@/components/ui/BizCareIcon";
import { SkipLink } from "@/components/ui/SkipLink";
import { Spinner } from "@/components/ui/Spinner";
import { authService } from "@/services/authService";

const emptySubscribe = () => () => {};

/**
 * Role-aware BizCare entry hub rendered at `/`.
 * Signed-in owners redirect to `/portal`, signed-in staff redirect to `/staff/inbox`,
 * and unauthenticated visitors see clear entry points to both consoles.
 */
export function EntryHub() {
  const router = useRouter();
  const isHydrated = useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false
  );
  const currentUser = isHydrated ? authService.getCurrentUser() : null;
  const redirectTarget =
    currentUser?.role === "owner"
      ? "/portal"
      : currentUser?.role === "staff"
        ? "/staff/inbox"
        : null;

  useEffect(() => {
    if (redirectTarget) {
      router.replace(redirectTarget);
    }
  }, [redirectTarget, router]);

  if (!isHydrated || redirectTarget) {
    return (
      <AuroraBackground className="grid place-items-center">
        <main id="main-content" tabIndex={-1} className="focus:outline-none">
          <h1 className="sr-only">BizCare — Nền tảng hỗ trợ khách hàng AI</h1>
          <div
            role="status"
            className="flex items-center gap-2.5 text-[13px] text-ink-soft"
          >
            <Spinner size="sm" decorative />
            Đang chuyển hướng không gian làm việc…
          </div>
        </main>
      </AuroraBackground>
    );
  }

  return (
    <AuroraBackground
      className="grid min-h-screen place-items-center px-4 py-10"
      contentClassName="w-full"
    >
      <SkipLink />
      <main
        id="main-content"
        tabIndex={-1}
        className="mx-auto w-full max-w-md focus:outline-none"
      >
        <div className="rounded-xl border border-edgeHair bg-surface p-6 shadow-card sm:p-8">
          <div className="flex items-center gap-2.5">
            <BizCareIcon className="h-7 w-7 shrink-0" />
            <span className="text-base font-bold tracking-tight text-ink">
              BizCare
            </span>
          </div>

          <div className="mt-5 space-y-1.5">
            <h1 className="text-xl font-semibold tracking-tight text-ink">
              Chọn không gian làm việc
            </h1>
            <p className="text-[13px] leading-relaxed text-ink-soft">
              Truy cập Cổng doanh nghiệp để quản trị kho tri thức và trợ lý AI,
              hoặc mở Hộp thư hỗ trợ để xử lý yêu cầu khách hàng.
            </p>
          </div>

          <nav
            aria-label="Điểm truy cập BizCare"
            className="mt-6 space-y-3"
          >
            <Link
              href="/portal"
              className="group flex items-center justify-between gap-3 rounded-lg border border-edgeHair bg-surface p-4 text-left shadow-lift bizcare-focus motion-safe:transition-colors motion-safe:duration-150 hover:border-accent/50 hover:bg-surface-subtle/60"
            >
              <div className="flex min-w-0 items-start gap-3">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent-ink">
                  <Building2 className="h-4 w-4" aria-hidden="true" />
                </span>
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-ink">
                    Cổng doanh nghiệp
                  </div>
                  <p className="mt-0.5 text-xs text-ink-mute">
                    Quản lý kho tri thức, cấu hình trợ lý AI, nhân viên và mã nhúng.
                  </p>
                </div>
              </div>
              <ArrowRight
                className="h-4 w-4 shrink-0 text-ink-mute motion-safe:transition-transform motion-safe:duration-150 group-hover:translate-x-0.5 group-hover:text-accent-ink"
                aria-hidden="true"
              />
            </Link>

            <Link
              href="/staff/inbox"
              className="group flex items-center justify-between gap-3 rounded-lg border border-edgeHair bg-surface p-4 text-left shadow-lift bizcare-focus motion-safe:transition-colors motion-safe:duration-150 hover:border-accent/50 hover:bg-surface-subtle/60"
            >
              <div className="flex min-w-0 items-start gap-3">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent-ink">
                  <Inbox className="h-4 w-4" aria-hidden="true" />
                </span>
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-ink">
                    Hộp thư hỗ trợ
                  </div>
                  <p className="mt-0.5 text-xs text-ink-mute">
                    Tiếp nhận ticket, phản hồi khách hàng và duyệt câu trả lời AI.
                  </p>
                </div>
              </div>
              <ArrowRight
                className="h-4 w-4 shrink-0 text-ink-mute motion-safe:transition-transform motion-safe:duration-150 group-hover:translate-x-0.5 group-hover:text-accent-ink"
                aria-hidden="true"
              />
            </Link>
          </nav>
        </div>
      </main>
    </AuroraBackground>
  );
}
