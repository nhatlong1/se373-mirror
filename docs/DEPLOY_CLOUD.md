# Deploy BizCare lên cloud (app-only)

> Dành cho trường hợp **Qdrant, SeaweedFS, embedding, PII-Tracer, LLM đã chạy sẵn trên server**.
> Mục tiêu: deploy backend + frontend + 2 mock API + 2 website mẫu, chỉ đổi `.env` để trỏ về hạ tầng có sẵn.

---

## 1. Kiến trúc app cần deploy

```text
Internet
  ├── app.example.com   -> frontend Next.js (Portal, Staff, Widget)
  ├── api.example.com   -> backend FastAPI
  └── demo.example.com  -> 2 website mẫu (/moc-mien/, /iron-viet/)

Nội bộ Docker:
  api       :8000  -> Qdrant / SeaweedFS / embedding / PII / LLM (bên ngoài)
  web       :3000
  mock-moc  :8010
  mock-gym  :8001
```

Chạy **1 instance backend** cho demo. Lý do: admission gate, orchestrator, SSE và một số state nằm trong RAM; nhiều worker/replica sẽ làm lệch state và tăng lock SQLite.

---

## 2. Copy gì lên server

```text
bizcare/
├── backend/                 # src, pyproject.toml, uv.lock, vendored/pyvi
├── frontend/                # src, public/embed.js, package.json, pnpm-lock.yaml
├── mock_apis/               # app + data/moc-mien-florist + data/iron-viet-fitness
├── demo/                    # moc-mien/, iron-viet/ (đã sửa embed URL)
└── deploy/
    ├── Dockerfile.backend
    ├── Dockerfile.frontend
    ├── Dockerfile.demo
    ├── Caddyfile
    ├── backend.prod.env
    └── compose.yml
```

Không copy: `.venv`, `node_modules`, `.next`, `.pytest_cache`, `.ruff_cache`, `docs`, `evals`, `tests`, `mock_apis/data/vibe-bakery` (workspace test).

---

## 3. `deploy/backend.prod.env`

```dotenv
# --- App ---
APP_ENV=development            # demo: bật dev fixtures; production thật đổi thành production
APP_HOST=0.0.0.0
APP_PORT=8000
APP_DEBUG=false
APP_CORS_ORIGINS=https://app.example.com
PUBLIC_BASE_URL=https://api.example.com
DOCS_URL=/docs
OPENAPI_URL=/openapi.json

# --- Hạ tầng có sẵn (đổi theo server của bạn) ---
QDRANT_URL=https://qdrant.example.com
QDRANT_API_KEY=...
FS_S3_ENDPOINT=https://s3.example.com
FS_S3_REGION=us-east-1
SEAWEEDFS_ACCESS_KEY=...
SEAWEEDFS_SECRET_KEY=...
EMBEDDING_ENDPOINT=https://embedding.example.com/v1
EMBEDDING_MODEL=embeddinggemma
PII_TRACER_URL=https://pii.example.com
PII_TRACER_TIMEOUT=15

# --- LLM ---
MODEL_PROVIDER=openai
MODEL_ID=gpt-4o-mini
OPENAI_API_KEY=...
OPENAI_BASE_URL=...

# --- 2 mock API trong compose ---
WORKSPACE_API_URLS=moc-mien-florist=http://mock-moc:8010,iron-viet-fitness=http://mock-gym:8001

# --- Volume paths ---
WORKSPACE_CONFIG_DIR=/app/mock_apis/data
AUTH_DB_PATH=/app/data/auth.db
TICKETS_DB_PATH=/app/data/tickets.db
CHANNELS_DB_PATH=/app/data/channels.db
CHECKPOINT_DIR=/app/data/checkpoints
LOCAL_TRACE_DIR=/app/traces

# --- Bắt buộc giữ cố định nếu đã có token Meta / pending actions ---
PENDING_ACTION_KEY=<chuỗi Fernet key>

# --- Meta ---
MESSENGER_APP_SECRET=...
MESSENGER_VERIFY_TOKEN=...
MESSENGER_DEFAULT_WORKSPACE_ID=moc-mien-florist
```

Tạo Fernet key nếu chưa có:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

> Nếu copy `channels.db` hoặc checkpoint từ local sang, **giữ nguyên `PENDING_ACTION_KEY`** cũ. Đổi key sẽ làm token Meta/pending action không giải mã được.

---

## 4. Dockerfiles + compose

### `deploy/Dockerfile.backend`

```dockerfile
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential curl \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv

WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
COPY backend/vendored ./vendored
RUN uv sync --frozen --no-dev

COPY backend/src ./src
COPY backend/scripts ./scripts
COPY mock_apis ./mock_apis

EXPOSE 8000
CMD ["uv", "run", "python", "src/main.py"]
```

### `deploy/Dockerfile.frontend`

```dockerfile
FROM node:22-alpine

RUN corepack enable
WORKDIR /app
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend ./

ARG NEXT_PUBLIC_USE_MOCK=false
ARG NEXT_PUBLIC_API_BASE_URL=https://api.example.com
ARG NEXT_PUBLIC_DEFAULT_WORKSPACE_ID=moc-mien-florist
ENV NEXT_PUBLIC_USE_MOCK=$NEXT_PUBLIC_USE_MOCK \
    NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL \
    NEXT_PUBLIC_DEFAULT_WORKSPACE_ID=$NEXT_PUBLIC_DEFAULT_WORKSPACE_ID

RUN pnpm build
EXPOSE 3000
CMD ["pnpm", "start", "-p", "3000"]
```

### `deploy/Dockerfile.demo`

```dockerfile
FROM nginx:alpine
COPY demo /usr/share/nginx/html
EXPOSE 80
```

### `deploy/compose.yml`

```yaml
name: bizcare-app

services:
  api:
    build:
      context: ..
      dockerfile: deploy/Dockerfile.backend
    env_file: ./backend.prod.env
    restart: unless-stopped
    depends_on: [mock-moc, mock-gym]
    volumes:
      - bizcare-data:/app/data
      - bizcare-workspaces:/app/mock_apis/data
      - bizcare-traces:/app/traces
      # Optional: chỉ bật khi cần ingest KB lần đầu (repo data nằm cạnh repo nhóm-02)
      # - ../data/moc-mien-florist/knowledge:/knowledge/moc-mien-florist/knowledge:ro
      # - ../data/gym_center/knowledge_base:/knowledge/gym_center/knowledge_base:ro

  web:
    build:
      context: ..
      dockerfile: deploy/Dockerfile.frontend
      args:
        NEXT_PUBLIC_API_BASE_URL: https://api.example.com
        NEXT_PUBLIC_USE_MOCK: "false"
    restart: unless-stopped

  mock-moc:
    build:
      context: ..
      dockerfile: deploy/Dockerfile.backend
    command: ["uv", "run", "python", "-m", "mock_apis", "moc-mien-florist", "--port", "8010", "--reset"]
    restart: unless-stopped
    volumes:
      - bizcare-workspaces:/app/mock_apis/data
      - bizcare-mock-state:/app/mock_apis/.state

  mock-gym:
    build:
      context: ..
      dockerfile: deploy/Dockerfile.backend
    command: ["uv", "run", "python", "-m", "mock_apis", "iron-viet-fitness", "--port", "8001", "--reset"]
    restart: unless-stopped
    volumes:
      - bizcare-workspaces:/app/mock_apis/data
      - bizcare-mock-state:/app/mock_apis/.state

  demo:
    build:
      context: ..
      dockerfile: deploy/Dockerfile.demo
    restart: unless-stopped

  caddy:
    image: caddy:2-alpine
    restart: unless-stopped
    ports: ["80:80", "443:443"]
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy-data:/data
      - caddy-config:/config
    depends_on: [api, web, demo]

volumes:
  bizcare-data:
  bizcare-workspaces:
  bizcare-traces:
  bizcare-mock-state:
  caddy-data:
  caddy-config:
```

### `deploy/Caddyfile`

```caddy
app.example.com {
    reverse_proxy web:3000
}
api.example.com {
    reverse_proxy api:8000
}
demo.example.com {
    reverse_proxy demo:80
}
```

> `--reset` trong mock là để seed lại dữ liệu demo mỗi lần container restart. Nếu muốn giữ state, bỏ `--reset` sau lần chạy đầu.

---

## 5. Build & chạy

```bash
cd bizcare
docker compose -f deploy/compose.yml up -d --build
docker compose -f deploy/compose.yml logs -f api
```

Kiểm tra:

```bash
curl https://api.example.com/health
curl http://127.0.0.1:8010/meta
curl http://127.0.0.1:8001/meta
```

Lần đầu backend sẽ chạy reconcile KB hơi lâu; chờ `Application startup complete`.

---

## 6. Seed dữ liệu demo

### Tài khoản

Với `APP_ENV=development`, backend tự seed fixtures (`owner_mocmien`, `staff_mocmien`, ...).
Nếu dùng production, tạo owner qua Portal hoặc seed riêng trước khi mở demo.

### KB của 2 workspace

Nếu Qdrant/SeaweedFS trên server **đã có dữ liệu** của `moc-mien-florist` và `iron-viet-fitness` thì bỏ qua bước này.
Nếu chưa, bật 2 dòng volume `knowledge` (đã comment sẵn trong `compose.yml`) rồi ingest một lần:

```bash
# mount thư mục data/moc-mien-florist/knowledge và data/gym_center/knowledge_base vào container
docker compose -f deploy/compose.yml exec api \
  uv run python scripts/ingest_synthetic_docs.py \
  --workspaces moc-mien-florist iron-viet-fitness \
  --workspace-dirs /knowledge/moc-mien-florist/knowledge /knowledge/gym_center/knowledge_base
```

Sau đó kiểm tra:

```text
Portal -> Tri thức -> Kiểm thử truy xuất
  câu hỏi: "Cửa hàng chính của Mộc Miên ở đâu?"
  kỳ vọng: RETRIEVED + chunk từ 02-chi-nhanh...
```

---

## 7. Sửa 2 website mẫu

Trong `demo/moc-mien/index.html` và `demo/iron-viet/index.html`:

```html
<script
  src="https://app.example.com/embed.js"
  data-workspace-id="moc-mien-florist"
  data-public-key="pk_live_..."
  async
></script>
```

Public key lấy từ `mock_apis/data/<workspace>/widget.json` (hoặc Portal → Mã nhúng).

Thêm domain demo vào allowlist:

```json
"allowed_domains": ["localhost", "demo.example.com"]
```

Sau đó mở:

```text
https://demo.example.com/moc-mien/
https://demo.example.com/iron-viet/
```

Bấm widget → gửi thử “Tiệm mở cửa mấy giờ?”.

> `demo/serve.mjs` chỉ dùng local; trên cloud dùng Nginx/Caddy như compose ở trên.

---

## 8. Kết nối Meta (token)

1. Tạo Meta App → Messenger → gắn Page.
2. Lấy **Page access token** (không dùng User token).
3. Portal → **Fanpage** → nhập Page ID + token → Lưu.
   - Backend seal token bằng `PENDING_ACTION_KEY`, không trả token ra API.
4. `.env` backend:
   ```dotenv
   MESSENGER_APP_SECRET=...
   MESSENGER_VERIFY_TOKEN=...
   PUBLIC_BASE_URL=https://api.example.com
   ```
5. Meta App → Webhooks:
   ```text
   Callback URL: https://api.example.com/api/v1/webhook/messenger
   Verify token: MESSENGER_VERIFY_TOKEN
   Subscribe: messages, messaging_postbacks
   ```
6. Portal → Fanpage → **Kiểm tra kết nối** → **Subscribe** → **Self-test webhook**.

Lưu ý:
- HTTPS bắt buộc.
- Mỗi Page chỉ gắn 1 workspace.
- Token chỉ nhập qua Portal, không commit/log.
- Giữ `PENDING_ACTION_KEY` cố định; đổi key phải nhập lại token.

---

## 9. Checklist trước demo

```text
[ ] /health OK
[ ] 2 mock /meta OK
[ ] Login owner/staff OK
[ ] KB query trả chunk cho cả 2 workspace
[ ] Widget trên demo domain trả lời + citation
[ ] Meta S9: token saved, webhook verified, subscribe OK
[ ] Gửi thử tin Messenger từ Page
[ ] PENDING_ACTION_KEY cố định
[ ] Volume data/ + mock_apis/data/ + mock_apis/.state/ + traces/ cố định
```

---

## 10. SQLite & lock (quan trọng khi deploy)

Hệ thống **cố ý tách nhiều DB** để giảm tranh chấp:

| DB | Mặc định | Dùng cho |
|---|---|---|
| `auth.db` | `data/auth.db` | user, session, workspace membership |
| `tickets.db` | `data/tickets.db` | ticket UC-04 |
| `channels.db` | `data/channels.db` | fanpage + Messenger outbound |
| `customer_profiles.db` | `data/customer_profiles.db` | hồ sơ khách UC-06 (WAL) |
| `checkpoints.db` | mỗi workspace | LangGraph checkpoint |
| `reviews.db` | mỗi workspace | review queue UC-08 |
| `pending_actions.db` | mỗi workspace | pending write |
| `mock_apis/.state/<workspace>.db` | mock | state giả lập |

Điều này giúp **giảm lock giữa các feature**, nhưng không loại bỏ hoàn toàn:
- `auth`, `tickets`, `channels`, `customer_profiles` vẫn **dùng chung** cho mọi workspace.
- Chỉ `customer_profiles` bật WAL; các DB còn lại dùng journal mặc định.
- `tickets` có timeout + retry; auth/channels/review/checkpoint chủ yếu dựa vào thread lock trong 1 process.

Khuyến nghị cho demo:
- Chạy **1 backend worker**.
- Không scale ngang nhiều replica nếu vẫn dùng SQLite.
- Nếu cần nhiều user đồng thời: bật WAL + `busy_timeout` cho các DB dùng chung, hoặc chuyển auth/tickets/channels sang Postgres.
- Không dùng chung file DB qua NFS nhiều máy.

---

## 11. Troubleshooting nhanh

| Hiện tượng | Kiểm tra |
|---|---|
| Widget trắng / bị chặn | `embed.js` URL đúng chưa; domain trong `widget.json`; public key khớp |
| Chat trả “chưa xử lý tự động” | workspace thiếu `meta.json`/business API `/meta` |
| FAQ trả “chưa có thông tin” | Qdrant/S3 chưa ingest hoặc ngưỡng quá cao |
| 401/403 | token/role/workspace membership |
| `database is locked` | nhiều worker/replica, hoặc ghi đồng thời; dùng 1 worker + WAL |
| Meta webhook không verify | `MESSENGER_APP_SECRET`, `VERIFY_TOKEN`, HTTPS, callback URL |
| Token Meta không dùng được | `PENDING_ACTION_KEY` đổi hoặc Page token hết hạn → nhập lại |
