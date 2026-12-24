import type { Metadata } from "next";
import { JetBrains_Mono, Plus_Jakarta_Sans } from "next/font/google";
import { QueryProvider } from "@/providers/QueryProvider";
import { HideNextDevBadge } from "@/components/system/HideNextDevBadge";
import "./globals.css";

const sans = Plus_Jakarta_Sans({
  subsets: ["latin", "vietnamese"],
  weight: ["300", "400", "500", "600", "700", "800"],
  variable: "--font-sans",
  display: "swap",
});

const mono = JetBrains_Mono({
  subsets: ["latin", "vietnamese"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: {
    default: "BizCare — Chat hỗ trợ khách hàng",
    template: "%s — BizCare",
  },
  description: "Chat widget hỗ trợ khách hàng bằng trợ lý AI, nhúng vào website doanh nghiệp qua embed.js",
  openGraph: {
    title: "BizCare — AI Helpdesk Agent Platform",
    description: "Nền tảng trợ lý AI hỗ trợ khách hàng đa doanh nghiệp: RAG có trích dẫn, công cụ nghiệp vụ & nhân viên duyệt.",
    siteName: "BizCare",
    locale: "vi_VN",
    type: "website",
  },
  twitter: {
    card: "summary_large_image",
    title: "BizCare — AI Helpdesk Agent Platform",
    description: "Nền tảng trợ lý AI hỗ trợ khách hàng đa doanh nghiệp: RAG có trích dẫn, công cụ nghiệp vụ & nhân viên duyệt.",
  },
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="vi" className={`${sans.variable} ${mono.variable}`}>
      <body
        suppressHydrationWarning
        className="antialiased m-0 p-0 overflow-hidden bg-transparent font-sans selection:bg-indigo-500 selection:text-white"
      >
        <QueryProvider>{children}</QueryProvider>
        <HideNextDevBadge />
      </body>
    </html>
  );
}
