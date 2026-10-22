import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Khung chat BizCare",
  description: "Chat widget chạy trong iframe trên website doanh nghiệp",
};

/**
 * Isolated layout for iframe embedding.
 * Completely decoupled from standard host app shell (no navbar, no footer).
 */
export default function WidgetLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <div className="w-full h-full min-h-screen bg-transparent p-0 m-0 overflow-hidden">
      {children}
    </div>
  );
}
