import type { Metadata } from "next";
import { QueryProvider } from "@/providers/QueryProvider";
import "./globals.css";

export const metadata: Metadata = {
  title: "BizCare — Chat hỗ trợ khách hàng",
  description: "Chat widget hỗ trợ khách hàng bằng trợ lý AI, nhúng vào website doanh nghiệp qua embed.js",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="vi">
      <body className="antialiased m-0 p-0 overflow-hidden bg-transparent selection:bg-blue-500 selection:text-white">
        <QueryProvider>{children}</QueryProvider>
      </body>
    </html>
  );
}
