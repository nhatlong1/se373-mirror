/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  reactStrictMode: true,
  // Không cho `next dev` tự chèn hướng dẫn AI vào AGENTS.md khi được chạy bởi AI coding agent
  agentRules: false,
  // Widget nằm trong iframe nhỏ: biểu tượng "N" của Next (chỉ có khi pnpm dev) sẽ đè lên ô nhập và nút chat.
  // Lỗi biên dịch/runtime vẫn được Next báo như bình thường.
  devIndicators: false,
  async headers() {
    return [
      {
        // Chặn nhúng iframe mặc định cho mọi route ngoài /widget (bao gồm /, /portal, /staff/*)
        source: "/((?!widget(?:/|$)).*)",
        headers: [
          {
            key: "X-Frame-Options",
            value: "DENY",
          },
          {
            key: "Content-Security-Policy",
            value: "frame-ancestors 'none'",
          },
        ],
      },
    ];
  },
};

export default nextConfig;
