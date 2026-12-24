import type { Metadata } from "next";
import React from "react";

export const metadata: Metadata = {
  title: "Hộp thư nhân viên",
  description: "Quản lý hàng đợi ticket và duyệt phản hồi của trợ lý AI cho nhân viên hỗ trợ BizCare",
};

export default function StaffLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <>{children}</>;
}
