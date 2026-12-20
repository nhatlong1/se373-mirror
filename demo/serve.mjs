// Server tĩnh rất nhỏ để mở các trang demo qua http:// (giống website thật), không cần cài thêm gì.
// Chạy từ thư mục gốc repo:   node demo/serve.mjs          → http://localhost:5500
// Đổi cổng (PowerShell):       $env:PORT=5600; node demo/serve.mjs
// Chỉ để demo trên máy cá nhân: chỉ nghe 127.0.0.1 và chỉ trả file nằm trong thư mục demo/.
import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { extname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(fileURLToPath(new URL(".", import.meta.url)));
const PORT = Number(process.env.PORT) || 5500;
const CONTENT_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".webp": "image/webp",
  ".woff2": "font/woff2",
  ".ico": "image/x-icon",
};

const server = createServer(async (req, res) => {
  try {
    const { pathname } = new URL(req.url ?? "/", "http://localhost");
    let filePath = resolve(ROOT, "." + decodeURIComponent(pathname));
    // Chặn đường dẫn kiểu /../ thoát ra ngoài thư mục demo/
    if (filePath !== ROOT && !filePath.startsWith(ROOT + sep)) throw new Error("forbidden");
    if ((await stat(filePath)).isDirectory()) filePath = join(filePath, "index.html");

    const body = await readFile(filePath);
    res.writeHead(200, {
      "Content-Type": CONTENT_TYPES[extname(filePath).toLowerCase()] ?? "application/octet-stream",
      "Cache-Control": "no-store",
    });
    res.end(body);
  } catch {
    res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
    res.end("404 - Không tìm thấy trang");
  }
});

server.on("error", (err) => {
  console.error(`Không mở được cổng ${PORT}: ${err.message}`);
  console.error("Thử cổng khác, vd (PowerShell): $env:PORT=5600; node demo/serve.mjs");
  process.exit(1);
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(`Demo đang chạy: http://localhost:${PORT}/`);
});
