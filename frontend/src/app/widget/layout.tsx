import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "BizCare Chat Widget",
  description: "Isolated iframe chat widget for BizCare Helpdesk",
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
