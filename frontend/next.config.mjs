/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Không cho `next dev` tự chèn hướng dẫn AI vào AGENTS.md khi được chạy bởi AI coding agent
  agentRules: false,
  // Widget nằm trong iframe nhỏ: biểu tượng "N" của Next (chỉ có khi pnpm dev) sẽ đè lên ô nhập và nút chat.
  // Lỗi biên dịch/runtime vẫn được Next báo như bình thường.
  devIndicators: false,
};

export default nextConfig;
