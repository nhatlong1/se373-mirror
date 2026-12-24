import type { Metadata } from "next";
import React from "react";
import { EntryHub } from "@/components/entry/EntryHub";

export const metadata: Metadata = {
  title: "BizCare — Chọn không gian làm việc",
};

/**
 * Root entry route: redirects signed-in owners to `/portal` and staff to `/staff/inbox`,
 * and renders a branded entry hub for unauthenticated visitors.
 * Embedded customer chat widgets continue to run exclusively on `/widget`.
 */
export default function HomePage() {
  return <EntryHub />;
}
