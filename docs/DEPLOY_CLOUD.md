# Deploy BizCare lên cloud (app-only)

> Dành cho trường hợp **Qdrant, SeaweedFS, embedding, PII-Tracer, LLM đã chạy sẵn trên server**.
> Mục tiêu: deploy backend + frontend + 2 mock API + 2 website mẫu, chỉ đổi `.env` để trỏ về hạ tầng có sẵn.
>
> **Cập nhật Portainer & GHCR (`linux/arm64`):** `deploy/compose.yml` chỉ dùng
> image dựng sẵn, không còn `build:`, và **bắt buộc** khai báo tag bất biến
> `BIZCARE_IMAGE_TAG` (ví dụ `sha-<short-sha>` hoặc semver `1.0.0`, không tự
> fallback về `latest`). Workflow `.github/workflows/docker-release.yml` tự động
> build `linux/arm64` cho máy Tailscale `oracle-vps-arm-1.li-pomano.ts.net`, đẩy
> lên GHCR và gắn SLSA build provenance (`gh attestation verify`). Xem hướng dẫn
> chi tiết trong [`deploy/README.md`](../deploy/README.md). Các lệnh `--build`
> cũ không còn đúng; `compose.host-proxy.yml` chỉ là override debug cho 2 mock API.

---

## 1. Kiến trúc app cần deploy

```text
Tailscale / Reverse proxy (oracle-vps-arm-1.li-pomano.ts.net, linux/arm64)
  ├── https://oracle-vps-arm-1.li-pomano.ts.net:3000 -> frontend Next.js (Portal, Staff, Widget)
  ├── https://oracle-vps-arm-1.li-pomano.ts.net:8000 -> backend FastAPI
  └── https://oracle-vps-arm-1.li-pomano.ts.net:8080 -> các website mẫu (/moc-mien/, /iron-viet/, /an-nhien/)

Nội bộ Docker:
  api       :8000  -> Qdrant / SeaweedFS / embedding / PII / LLM (bên ngoài)
  web       :3000
  demo      :80
  mock-moc  :8010
  mock-gym  :8001
```

Chạy **1 instance backend** cho demo. Lý do: admission gate, orchestrator, SSE và một số state nằm trong RAM; nhiều worker/replica sẽ làm lệch state và tăng lock SQLite.

Stack `deploy/compose.yml` dành cho **Docker Standalone** (Portainer Docker environment), không dùng cho Swarm: có `container_name`, `depends_on` health condition và `restart` policy.

---

## 2. Copy gì lên server

```text
bizcare/
├── backend/                 # src, pyproject.toml, uv.lock, vendored/pyvi
├── frontend/                # src, public/embed.js, package.json, pnpm-lock.yaml
├── mock_apis/               # app + data/moc-mien-florist + data/iron-viet-fitness
├── vendor/                  # pii_tracer_client + model assets
├── demo/                    # moc-mien/, iron-viet/ (đã sửa embed URL)
├── .dockerignore
├── deploy/
│   ├── Dockerfile.backend
│   ├── Dockerfile.frontend
│   ├── Dockerfile.demo
│   ├── compose.yml              # Portainer stack, image dựng sẵn
│   ├── compose.host-proxy.yml   # debug local cho mock API
│   ├── Caddyfile                # tham chiếu reverse proxy
│   ├── README.md                # walkthrough build + Portainer
│   ├── backend.prod.env.example # tham chiếu backend; compose không tự nạp
│   └── .env.example             # mẫu env đầy đủ cho stack
└── docs/DEPLOY_CLOUD.md
```

Không copy: `.venv`, `node_modules`, `.next`, `.pytest_cache`, `.ruff_cache`, `docs`, `evals`, `tests`.

---

## 3. Deploy env (`deploy/.env`)

`deploy/.env.example` là mẫu đầy đủ. Với Portainer, dán các key cần thiết vào
stack environment; compose không tự nạp file env.

```dotenv
# --- Image và port ---
BIZCARE_IMAGE_REGISTRY=ghcr.io/nhatlong1/se373-mirror
# Bắt buộc: tag bất biến do .github/workflows/docker-release.yml publish (ví dụ sha-abc1234 hoặc 1.0.0)
BIZCARE_IMAGE_TAG=sha-<short-sha>
BIZCARE_BIND_ADDRESS=127.0.0.1
API_PORT=8000
WEB_PORT=3000
DEMO_PORT=8080

# --- App ---
APP_ENV=development            # demo: bật dev fixtures; production thật đổi thành production
APP_DEBUG=false
# Thêm mọi origin trình duyệt tải Portal hoặc widget.
APP_CORS_ORIGINS=https://oracle-vps-arm-1.li-pomano.ts.net:3000,https://oracle-vps-arm-1.li-pomano.ts.net:8080
PUBLIC_BASE_URL=https://oracle-vps-arm-1.li-pomano.ts.net:8000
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
KNOWLEDGE_RECONCILE_ON_STARTUP=true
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
CUSTOMER_PROFILES_DB_PATH=/app/data/customer_profiles.db
CHECKPOINT_DIR=/app/data/checkpoints
AUDIT_DIR=/app/data/audit
LOCAL_TRACE_DIR=/app/traces

# --- Workflow ---
UC02_AGENT=agents.uc02_faq.agent:create
HUMAN_REVIEW_ENABLED=true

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

## 4. Files deploy (đã có sẵn trong `deploy/`)

```text
deploy/
├── Dockerfile.backend
├── Dockerfile.frontend
├── Dockerfile.demo
├── compose.yml              # Portainer stack, image dựng sẵn
├── compose.host-proxy.yml   # debug local cho mock API
├── Caddyfile                # tham chiếu reverse proxy
├── README.md                # walkthrough build + Portainer
├── backend.prod.env.example # tham chiếu backend; compose không tự nạp
└── .env.example             # mẫu env đầy đủ cho stack
```

- `Dockerfile.backend` copy `backend/`, `vendor/`, `mock_apis/` để giữ đúng đường dẫn `pii_tracer_client` và chạy được mock API.
- `Dockerfile.frontend` build Next.js với các `NEXT_PUBLIC_*` truyền lúc build image qua repository variables hoặc `workflow_dispatch` (mặc định `NEXT_PUBLIC_API_BASE_URL=https://oracle-vps-arm-1.li-pomano.ts.net:8000`).
- `Dockerfile.demo` copy `demo/` vào Nginx và tự động thay `http://localhost:3000/embed.js` bằng `${DEMO_WIDGET_BASE_URL}/embed.js` trên cả 4 file HTML (`moc-mien`, `iron-viet`, `an-nhien`, `unauthorized`; mặc định `https://oracle-vps-arm-1.li-pomano.ts.net:3000`).
- `compose.yml` chạy api, web, mock-moc, mock-gym, demo từ image `linux/arm64` dựng sẵn trên GHCR với `BIZCARE_IMAGE_TAG` bắt buộc; **không còn `build:`**; Caddy không nằm trong stack, dùng reverse proxy hoặc `tailscale serve` riêng. Qdrant/SeaweedFS/embedding/PII là dịch vụ ngoài.
- `.dockerignore` ở repo root loại `.venv`, `node_modules`, `.next`, tests, cached/state.

Xác minh SLSA build provenance trước khi deploy (tải artifact `release-digests-sha256` từ workflow **Docker Release** nếu muốn ghim theo digest):

```bash
export REGISTRY=ghcr.io/nhatlong1/se373-mirror
export REPO=nhatlong1/se373-mirror
export TAG=sha-<short-sha>

for image in api web demo; do
  gh attestation verify "oci://$REGISTRY/$image:$TAG" --repo "$REPO"
done
```

Chuẩn bị file env:

```bash
cd deploy
cp .env.example .env
# sửa domain/API URL trong .env
# backend.prod.env.example chỉ là bản tham chiếu backend; compose không tự nạp
```

### Cách A — Portainer (khuyến nghị)

- **Portainer 2.45 LTS GitOps (nhánh `staging`):** Xem hướng dẫn chi tiết thiết lập
  Repository stack (`refs/heads/staging`, `deploy/compose.yml`, polling/webhook,
  re-pull image, xác thực GHCR) tại
  [`deploy/PORTAINER_GITOPS.md`](../deploy/PORTAINER_GITOPS.md).
- **Web editor / build image thủ công:** Xem hướng dẫn build image, push registry
  và tạo stack trong [`deploy/README.md`](../deploy/README.md).

### Cách B — CLI trên máy có Docker

Image phải được build và push trước; compose không còn `build:`.

```bash
docker compose --env-file .env -f compose.yml up -d
```

`compose.yml` đã publish api/web/demo trên `127.0.0.1`. Trỏ `tailscale serve` hoặc reverse proxy hiện có trên `oracle-vps-arm-1.li-pomano.ts.net`:

```text
https://oracle-vps-arm-1.li-pomano.ts.net:3000 -> http://127.0.0.1:3000
https://oracle-vps-arm-1.li-pomano.ts.net:8000 -> http://127.0.0.1:8000
https://oracle-vps-arm-1.li-pomano.ts.net:8080 -> http://127.0.0.1:8080
```

`compose.host-proxy.yml` chỉ còn là override debug local cho 2 mock API; nó
bind `127.0.0.1` và không cần cho Portainer.

## 5. Kiểm tra

```bash
# Từ thư mục gốc repo
curl https://oracle-vps-arm-1.li-pomano.ts.net:8000/health
docker compose --env-file deploy/.env -f deploy/compose.yml exec mock-moc curl -fsS http://127.0.0.1:8010/meta
docker compose --env-file deploy/.env -f deploy/compose.yml exec mock-gym curl -fsS http://127.0.0.1:8001/meta
```

Lần đầu backend sẽ chạy reconcile KB hơi lâu; chờ `Application startup complete`.

---

## 6. Seed dữ liệu demo

### Tài khoản

Với `APP_ENV=development`, backend tự seed fixtures (`owner_mocmien`, `staff_mocmien`, ...).
Nếu dùng production, tạo owner qua Portal hoặc seed riêng trước khi mở demo.

### KB của 2 workspace

Nếu Qdrant/SeaweedFS trên server **đã có dữ liệu** của `moc-mien-florist` và `iron-viet-fitness` thì bỏ qua bước này.
Nếu chưa, ingest một lần. Stack Portainer không có source checkout nên `compose.yml`
không mount thư mục tài liệu; truyền thư mục đó bằng `-v` khi chạy một container tạm.
Thay `<knowledge-dir>` bằng thư mục tài liệu thật trên máy chạy lệnh:

```bash
# Chạy từ thư mục gốc repo, trên máy có Docker và có thư mục tài liệu.
docker compose --env-file deploy/.env -f deploy/compose.yml run --rm \
  -v "<knowledge-dir>:/knowledge:ro" api \
  uv run python scripts/ingest_synthetic_docs.py \
  --workspaces moc-mien-florist iron-viet-fitness \
  --workspace-dirs /knowledge/moc-mien-florist /knowledge/gym_center
```

Repo này không kèm sẵn thư mục knowledge; nếu tài liệu chỉ có trong Portal, tải lên
qua **Portal → Tri thức** thay vì chạy lệnh trên.

Sau đó kiểm tra:

```text
Portal -> Tri thức -> Kiểm thử truy xuất
  câu hỏi: "Cửa hàng chính của Mộc Miên ở đâu?"
  kỳ vọng: RETRIEVED + chunk từ 02-chi-nhanh...
```

---

## 7. Website mẫu và widget allowlist

Không cần sửa tay các file HTML demo trong repo. Khi build image `demo`,
`deploy/Dockerfile.demo` nhận build-arg `DEMO_WIDGET_BASE_URL` (mặc định
`https://oracle-vps-arm-1.li-pomano.ts.net:3000`, có thể đổi qua repository
variable hoặc `workflow_dispatch`) và tự động thay `http://localhost:3000/embed.js`
trên cả 4 file: `demo/moc-mien/index.html`, `demo/iron-viet/index.html`,
`demo/an-nhien/index.html`, và `demo/unauthorized/index.html`:

```html
<script
  src="https://oracle-vps-arm-1.li-pomano.ts.net:3000/embed.js"
  data-workspace-id="moc-mien-florist"
  data-public-key="pk_live_..."
  async
></script>
```

Public key lấy từ `mock_apis/data/<workspace>/widget.json` (hoặc Portal → Mã nhúng).

Thêm domain demo vào allowlist:

```json
"allowed_domains": ["localhost", "oracle-vps-arm-1.li-pomano.ts.net"]
```

Sau đó mở:

```text
https://oracle-vps-arm-1.li-pomano.ts.net:8080/moc-mien/
https://oracle-vps-arm-1.li-pomano.ts.net:8080/iron-viet/
https://oracle-vps-arm-1.li-pomano.ts.net:8080/an-nhien/
```

Bấm widget → gửi thử “Tiệm mở cửa mấy giờ?”.

> `demo/serve.mjs` chỉ dùng local; trên cloud dùng Nginx trong image `demo` hoặc reverse proxy hiện có (Caddy chỉ là tham chiếu).

---

## 8. Kết nối Meta (token)

1. Tạo Meta App → Messenger → gắn Page.
2. Lấy **Page access token** (không dùng User token).
3. Portal → **Fanpage** → nhập Page ID + token → Lưu.
   - Backend seal token bằng `PENDING_ACTION_KEY`, không trả token ra API.
4. Stack environment trong Portainer (hoặc `deploy/.env` khi chạy CLI):
   ```dotenv
   MESSENGER_APP_SECRET=...
   MESSENGER_VERIFY_TOKEN=...
   PUBLIC_BASE_URL=https://oracle-vps-arm-1.li-pomano.ts.net:8000
   ```
5. Meta App → Webhooks:
   ```text
   Callback URL: https://oracle-vps-arm-1.li-pomano.ts.net:8000/api/v1/webhook/messenger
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
[ ] Named volume bizcare-data + bizcare-workspaces + bizcare-mock-state + bizcare-traces còn nguyên
```

---

## 10. SQLite & lock (quan trọng khi deploy)

Hệ thống **cố ý tách nhiều DB** để giảm tranh chấp:

| DB | Mặc định | Dùng cho |
|---|---|---|
| `auth.db` | `/app/data/auth.db` | user, session, workspace membership |
| `tickets.db` | `/app/data/tickets.db` | ticket UC-04 |
| `channels.db` | `/app/data/channels.db` | fanpage + Messenger outbound |
| `customer_profiles.db` | `/app/data/customer_profiles.db` | hồ sơ khách UC-06 (WAL) |
| `checkpoints.db` | `<CHECKPOINT_DIR>/<workspace>/` | LangGraph checkpoint |
| `reviews.db` | `<CHECKPOINT_DIR>/<workspace>/` | review queue UC-08 |
| `pending_actions.db` | `<CHECKPOINT_DIR>/<workspace>/` | pending write |
| `mock_apis/.state/<workspace>.db` | `/app/mock_apis/.state/` | state giả lập |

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
