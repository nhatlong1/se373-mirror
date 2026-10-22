import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "BizCare — AI Helpdesk Chat Widget",
  description: "Core Web Chat Widget for tenant website iframe embedding",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="antialiased m-0 p-0 overflow-hidden bg-transparent selection:bg-blue-500 selection:text-white">
        {children}
      </body>
    </html>
  );
}
