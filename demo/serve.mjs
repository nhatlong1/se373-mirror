// Server tĩnh rất nhỏ để mở các trang demo qua http:// (giống website thật), không cần cài thêm gì.
// Chạy từ thư mục gốc repo:   node demo/serve.mjs          → http://localhost:5500
// Đổi cổng (PowerShell):       $env:PORT=5600; node demo/serve.mjs
// Chỉ để demo trên máy cá nhân: chỉ nghe 127.0.0.1 và chỉ trả file nằm trong thư mục demo/.
// Trang quản lý (/<site>/quan-ly/) đọc dữ liệu qua 2 đường GET chỉ-đọc dưới đây, được chuyển tiếp tới API giả lập:
//   /api/<site>/meta  -> <API>/meta        /api/<site>/state -> <API>/_admin/state
// Đổi địa chỉ API (PowerShell): $env:MOC_MIEN_API="http://127.0.0.1:8010"; $env:IRON_VIET_API="http://127.0.0.1:8001"
import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { extname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(fileURLToPath(new URL(".", import.meta.url)));
const PORT = Number(process.env.PORT) || 5500;
const MOCK_APIS = {
  "moc-mien": process.env.MOC_MIEN_API || "http://127.0.0.1:8010",
  "iron-viet": process.env.IRON_VIET_API || "http://127.0.0.1:8001",
  "an-nhien": process.env.AN_NHIEN_API || "http://127.0.0.1:8020",
};
const API_ROUTES = { meta: "/meta", state: "/_admin/state", load: "/_admin/load" };

async function readBody(req) {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  return Buffer.concat(chunks).toString("utf8");
}

async function proxyApi(req, res, site, route) {
  const send = (status, body) => {
    res.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
    res.end(body);
  };
  const base = MOCK_APIS[site];
  if (!base) return send(404, JSON.stringify({ error: "Không có website này" }));
  const expectedMethod = route === "load" ? "POST" : "GET";
  if (req.method !== expectedMethod) return send(405, JSON.stringify({ error: `Chỉ hỗ trợ ${expectedMethod}` }));
  try {
    const init = { method: expectedMethod, signal: AbortSignal.timeout(4000) };
    if (expectedMethod === "POST") {
      init.headers = { "Content-Type": "application/json" };
      init.body = await readBody(req);
    }
    const upstream = await fetch(base + API_ROUTES[route], init);
    send(upstream.status, await upstream.text());
  } catch {
    send(502, JSON.stringify({ error: `Không kết nối được API giả lập tại ${base}` }));
  }
}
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
    const api = /^\/api\/([a-z-]+)\/(meta|state|load)$/.exec(pathname);
    if (api) return await proxyApi(req, res, api[1], api[2]);
    // Chuyển hướng URL chính sách cũ (/<site>/chinh-sach/...) về SPA tại /<site>/#chinh-sach/<slug>
    const legacyPolicy = /^\/(moc-mien|iron-viet|an-nhien)\/chinh-sach(?:\/([a-z0-9-]+)\.html|\/)?$/.exec(pathname);
    if (legacyPolicy) {
      const slug = legacyPolicy[2] ? `/${legacyPolicy[2]}` : "";
      res.writeHead(302, { Location: `/${legacyPolicy[1]}/#chinh-sach${slug}` });
      return res.end();
    }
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
