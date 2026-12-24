# AGENTS.md — BizCare Frontend (Customer Widget · Business Portal · Staff Inbox)

## 1. Project Context & Scope

- **Project**: BizCare — Multi-Tenant AI Helpdesk Platform (SE373 Course - Team 2).
- **Role of `frontend/`**: the web app for the three software blocks required by section 5 of the project brief:

| Block (brief §5)                                          | Route (proposed)       | Users                   | Status              |
| --------------------------------------------------------- | ---------------------- | ----------------------- | ------------------- |
| (b) Customer channel: chat widget + `<script>` embed code | `/widget`, `/embed.js` | Customers (public)      | In progress (P1-T3) |
| (a) Self-service portal                                   | `/portal/...`          | Business owners (login) | Planned             |
| (c) Staff inbox                                           | `/inbox/...`           | Support staff (login)   | Planned             |

- **Mock host websites** of the fictional businesses live in `demo/` at the repo root, never inside `frontend/`.
- **Messenger** (brief §5b) is backend work (webhook); the portal only needs a "connect fanpage" screen if the team picks that channel (not decided).
- **Active System Use Cases** (team scope):
  - `UC-01`: Intent classification & customer entity extraction
  - `UC-02`: Grounded FAQ & Policy answers with citations
  - `UC-03`: Order & Booking lookup via tools with identity verification (phone + code)
  - `UC-04`: Structured Ticket creation & lifecycle tracking — needs an Inbox screen where staff update/close tickets; the agent must never set `resolved`/`closed` itself.
  - `UC-06`: Multi-turn memory, compaction & PII masking
  - `UC-08`: Reviewer agent checking replies before sending
- UC-05 (handoff) and UC-07 (approvals) are not in team scope: no handoff/approval screens; the widget's _"Gặp nhân viên"_ button only shows how to contact staff.
- Brief §5 also requires the app to show agent progress and results for every submitted UC (planned: ticket + per-turn trace view in the Inbox).

## 2. Technical Stack

- **Framework**: Next.js 16+ (App Router), React 19, TypeScript (strict mode).
- **Styling**: Tailwind CSS 3, responsive; the widget uses a transparent canvas for iframe embedding.
- **Package Manager**: pnpm 10.26.0 only (never npm/yarn for project dependencies).
- Next.js 16 has breaking changes: read the matching guide in `node_modules/next/dist/docs/` before using an unfamiliar API.
- **Linting**: `pnpm lint` runs ESLint directly (`eslint . --max-warnings 0`) using the Next.js 16 flat config in `eslint.config.mjs` (`next lint` was removed in Next.js 16); any warning or error fails the check, matching CI.
- `next.config.mjs`: `agentRules: false` (stops `next dev` from appending text to this file), `devIndicators: false`.
- Next.js 16 still renders its DevTools issues/insights toast even with `devIndicators: false`; `src/components/system/HideNextDevBadge.tsx` hides only that toast in development (the error overlay stays available).

## 3. Architecture

```text
Business website ──<script src=".../embed.js" data-workspace-id="...">──► iframe /widget?workspace_id=...
  └─ components/widget → hooks/useChat.ts → services/chatService.ts
       ├─ NEXT_PUBLIC_USE_MOCK=true  → mockChatClient.ts (500–1000 ms simulated latency)
       └─ NEXT_PUBLIC_USE_MOCK=false → POST {NEXT_PUBLIC_API_BASE_URL}/api/chat/message
Business owner ──► /portal/... (login) ──► APIs pending agreement with backend   [Planned]
Support staff  ──► /inbox/...  (login) ──► APIs pending agreement with backend   [Planned]
```

## 4. Core Architectural Rules (all blocks)

1. **Decoupled Service Layer**: UI components must **NEVER** call `fetch` or `axios` directly.
   - All network calls go through `src/services/` (chat: `chatService.ts`); portal/inbox add their own services.
   - `NEXT_PUBLIC_USE_MOCK=true` → `mockChatClient.ts`; `false` → real backend `POST /api/chat/message` (empty `NEXT_PUBLIC_API_BASE_URL` = local stub route).
   - `NEXT_PUBLIC_*` values are inlined at build time: restart `pnpm dev` / rebuild after changing them.
2. **Standardized API Contracts** (`src/types/chat.ts`):
   - Request: `{ workspace_id: string; session_id: string; message: string }`
   - Response: `{ reply: string; timestamp: string; run_id?: string }`
3. **State Management**: widget state (session, messages, open/closed, loading, escalation notice) lives in `src/hooks/useChat.ts`.
4. **Copy & Business Data**: every UI string lives in `src/config/constants.ts`; public business info comes only from `src/config/workspaces.ts`. Never invent prices, policies or phone numbers.

## 5. Widget Rules (public — in progress, P1-T3)

- Businesses embed the widget with `public/embed.js`, never a hand-written iframe. `/` and `/widget` currently both render the widget (`bg-transparent`, `overflow-hidden`).
- Query params: `workspace_id` (public identifier, tenant isolation) and optional `session_id`. No login, no secrets.
- Mandatory UI (brief): fixed notice _"Bạn đang trò chuyện với trợ lý AI"_, _"Gặp nhân viên"_ button, first message says it is an AI assistant + how to reach staff, typing indicator, session kept on reload and after closing the tab (`localStorage` per workspace, 7-day expiry).
- `postMessage`: `BIZCARE_WIDGET_EXPAND` / `BIZCARE_WIDGET_MINIMIZE` (widget → host), `BIZCARE_HOST_LAYOUT { fullscreen }` (host → widget). `embed.js` checks `event.origin` and `event.source`.
- The quick-help area is a single `Menu` trigger that opens the branched popup; do not add a horizontal row of quick-reply pills.

## 6. Portal & Inbox Rules (planned — do not build before the API is agreed)

- Login required. Roles: business owner → portal, support staff → inbox; users only see data of their own workspace.
- Login mechanism and all portal/inbox APIs are pending agreement with backend: do not invent endpoints.
- The root layout is tuned for the iframe widget (transparent, `overflow-hidden`): portal and inbox need their own layout.

## 7. Security

- No secrets, tokens or API keys in frontend code: every `NEXT_PUBLIC_*` value is readable by any visitor.
- Commit only `.env.example`; all other `.env*` files are blocked by `.gitignore`.
- The allowed-domain list for embedding is enforced by the backend (pending agreement).

## 8. Coding Conventions

- Use `@/*` import alias mapped to `./src/*`.
- Component naming: PascalCase (`WidgetHeader.tsx`).
- Service / Hook naming: camelCase (`useChat.ts`, `chatService.ts`).
- Clean separation: keep business logic in services and hooks, UI purely in components.

## 9. Local Verification (CI Parity)

Run these commands from `frontend/` before pushing to match the `frontend` job in `.github/workflows/ci.yml`:

```bash
pnpm install --frozen-lockfile
pnpm lint # runs `eslint . --max-warnings 0` (fails on any warning or error, matching CI)
pnpm typecheck
pnpm test
NEXT_TELEMETRY_DISABLED=1 \
  NEXT_PUBLIC_USE_MOCK=false \
  NEXT_PUBLIC_API_BASE_URL=http://localhost:8000 \
  NEXT_PUBLIC_DEFAULT_WORKSPACE_ID=moc-mien-florist \
  pnpm build
```
