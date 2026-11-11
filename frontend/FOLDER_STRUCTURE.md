# Frontend Folder Structure & Architecture Guide

> **Module**: BizCare frontend — Customer Widget (in progress, P1-T3) · Business Portal (planned) · Staff Inbox (planned)  
> **Repository Scope**: `nhom-02/frontend` (mock host websites: `nhom-02/demo`)  
> **Tech Stack**: Next.js 16+ (App Router), React 19, TypeScript, Tailwind CSS 3, pnpm  
> **Requirements**: project brief, section 5 "Phần mềm" (portal, customer channel, staff inbox)  

---

## 1. Architectural Overview

Section 5 of the brief asks for a platform where businesses plug the helpdesk agent into their own channels. The frontend hosts all three blocks; only the customer channel is being built now.

| Block (brief §5) | Route (proposed) | Users | Status |
|---|---|---|---|
| (b) Customer channel: chat widget + `<script>` embed code | `/widget`, `/embed.js` | Customers (public, no login) | In progress (P1-T3) |
| (b) Mock host websites of fictional businesses | `demo/` (repo root, served separately) | Demo viewers | In progress (P1-T3) |
| (b) Messenger channel | — (webhook lives in the backend) | Customers | Not decided |
| (a) Self-service portal | `/portal/...` | Business owners (login) | Planned |
| (c) Staff inbox | `/inbox/...` | Support staff (login) | Planned |

```text
Business website (e.g. demo/moc-mien)
  └─ <script src="https://<widget-domain>/embed.js" data-workspace-id="...">
       └─ public/embed.js creates a fixed iframe → /widget?workspace_id=...        [In progress (P1-T3)]
            ├─ postMessage: EXPAND / MINIMIZE (widget → host), HOST_LAYOUT (host → widget)
            └─ components/widget → hooks/useChat.ts → services/chatService.ts
                 ├─ NEXT_PUBLIC_USE_MOCK=true  → mockChatClient (in the browser, 500–1000 ms latency)
                 └─ NEXT_PUBLIC_USE_MOCK=false → apiChatClient → POST {API_BASE_URL}/api/chat/message

Business owner → /portal/... (login) → portal services → APIs pending agreement with backend   [Planned]
Support staff  → /inbox/...  (login) → inbox services  → APIs pending agreement with backend   [Planned]
```

---

## 2. Directory Tree

### 2.1 Current tree (branch P1-T3 — in progress)

```text
nhom-02/
├── .gitignore                                    # Blocks every .env* file except .env.example
├── README.md
├── demo/                                         # Mock host websites (outside frontend/)
│   ├── README.md                                 # How to run the demo
│   ├── index.html                                # Links to both demo websites
│   ├── serve.mjs                                 # Tiny static server: node demo/serve.mjs → http://localhost:5500
│   ├── moc-mien/index.html                       # Mộc Miên Florist (workspace moc-mien-florist)
│   └── iron-viet/index.html                      # Iron Việt Fitness (workspace iron-viet-fitness)
└── frontend/
    ├── .env.example                              # Environment variables template (the only env file in git)
    ├── .gitignore
    ├── AGENTS.md                                 # Rules for AI coding agents (<100 lines)
    ├── FOLDER_STRUCTURE.md                       # This document
    ├── next.config.mjs                           # agentRules: false, devIndicators: false
    ├── package.json                              # pnpm@10.26.0, Next.js 16, React 19, Tailwind 3
    ├── pnpm-lock.yaml
    ├── postcss.config.mjs
    ├── tailwind.config.ts
    ├── tsconfig.json                             # Path alias (@/*) and TypeScript compiler rules
    ├── public/
    │   └── embed.js                              # <script> embed code, served at /embed.js
    └── src/
        ├── app/                                  # Next.js 16+ App Router
        │   ├── api/chat/message/route.ts         # Local stub: POST /api/chat/message
        │   ├── widget/
        │   │   ├── layout.tsx                    # Isolated layout for the iframe
        │   │   └── page.tsx                      # /widget?workspace_id=...&session_id=...
        │   ├── globals.css
        │   ├── layout.tsx                        # Root layout (lang="vi", transparent, overflow-hidden — tuned for the iframe)
        │   ├── not-found.tsx
        │   └── page.tsx                          # "/" also renders the widget for now
        ├── components/
        │   ├── ui/                               # Shared primitives (Avatar, Badge, Button, Spinner) — not used yet
        │   └── widget/                           # Chat widget components (section 3)
        ├── config/
        │   ├── constants.ts                      # UI text, message builders, mock replies, limits, postMessage names
        │   ├── env.ts                            # NEXT_PUBLIC_* variables
        │   └── workspaces.ts                     # Public info per workspace; unknown id → generic profile
        ├── hooks/
        │   ├── index.ts                          # Barrel export for all custom hooks
        │   ├── useAutoScroll.ts                  # Scrolls the message container itself (not scrollIntoView)
        │   ├── useChat.ts                        # Widget state and actions
        │   └── useSendMessage.ts                 # TanStack Query mutation hook for chat messaging
        ├── providers/
        │   └── QueryProvider.tsx                 # TanStack Query client provider for React 19 / Next.js
        ├── services/                             # Decoupled service layer
        │   ├── index.ts                          # Barrel export for services
        │   ├── apiChatClient.ts                  # Real backend client (15 s timeout, validates `reply`)
        │   ├── chatService.ts                    # Switches mock / real by NEXT_PUBLIC_USE_MOCK
        │   ├── chatStorage.ts                    # localStorage persistence per workspace (try/catch, validated)
        │   └── mockChatClient.ts                 # Keyword-based Vietnamese sample replies, 500–1000 ms latency
        ├── types/
        │   ├── chat.ts                           # API data contract + UI models
        │   └── index.ts                          # Barrel export
        └── utils/                                # Shared utilities
            ├── index.ts                          # Barrel export
            └── utils.ts                          # cn(), createId() (UUID), formatMessageTime()
```

### 2.2 Planned additions (not built yet)

```text
frontend/src/
├── app/
│   ├── login/                                    # Shared login page for portal and inbox (proposed)
│   ├── portal/...                                # Business owner screens, section 4.1 (proposed route)
│   └── inbox/...                                 # Support staff screens, section 4.2 (proposed route)
├── components/
│   ├── portal/
│   └── inbox/
└── services/                                     # Portal/inbox services — endpoints pending agreement with backend
```

- `portal/` and `inbox/` need their own layout: the root `layout.tsx` is tuned for the iframe widget (transparent, `overflow-hidden`).
- Whether `/` keeps rendering the widget is decided when the portal is built.

---

## 3. Widget & Embed Details (in progress — P1-T3)

### `src/types/chat.ts` (API Data Contract — unchanged)
```ts
export interface ChatRequestPayload {
  workspace_id: string; // Tenant identification
  session_id: string;   // Multi-turn conversation identifier
  message: string;      // User input text
}

export interface ChatResponsePayload {
  reply: string;        // Agent response text
  timestamp: string;    // ISO timestamp
  run_id?: string;      // Observability execution trace identifier
}
```
- **`ChatMessage`**: UI model with `sender: "user" | "agent" | "system"`; `timestamp` is ISO 8601 and is shown as `14:05`.

### `src/services/` (Decoupled Service Layer)
UI components **never** call `fetch` directly.
- `chatService.ts`: switches on `ENV.USE_MOCK` (`NEXT_PUBLIC_USE_MOCK`).
- `mockChatClient.ts`: 500–1000 ms latency; accent-insensitive keyword rules return Vietnamese sample replies for the right workspace — order lookup (asks for order code + buyer's phone), booking (asks for booking code + phone), price (no numbers, points to the hotline), opening hours (hotline hours only), "gặp nhân viên" (contact info), default reply.
- `apiChatClient.ts`: `POST {NEXT_PUBLIC_API_BASE_URL}/api/chat/message` (empty base URL = local stub route), 15 s timeout, rejects responses without a string `reply`.
- `chatStorage.ts`: `localStorage` persistence per workspace (7-day expiry) with payload schema validation.

### `src/hooks/useChat.ts` + `src/services/chatStorage.ts` (State)
- State: `workspaceId` (URL, fallback `NEXT_PUBLIC_DEFAULT_WORKSPACE_ID`), `workspace` profile, `sessionId` (UUID), `messages`, `isOpen`, `isReady`, `isLoading`, `error`.
- The session is restored/saved in `localStorage` under `bizcare:chat:<workspace_id>` **after mount** (the server has no `localStorage`; reading it during render would break hydration). Storage errors are ignored: the widget still works, it just does not persist.
- A new session starts minimized with a welcome message stating it is an AI assistant and how to reach staff; the open/closed state is remembered.
- `requestHumanEscalation()`: adds the workspace's hotline/Zalo/hours message (not repeated if it was just shown). There is no real handoff (UC-05 not in scope).

### `src/config/`
- `constants.ts`: all UI text, welcome/escalation message builders, mock replies, limits, `postMessage` names.
- `workspaces.ts`: public info of `moc-mien-florist` and `iron-viet-fitness` (ids pending leader confirmation). Unknown ids get a generic profile with no contact info — never another business's data.

### `src/components/widget/`
1. **`ChatWidget.tsx`**: root coordinator; fills the iframe and talks to the host page via `postMessage`.
2. **`WidgetLauncher.tsx`**: round button shown while minimized.
3. **`WidgetWindow.tsx`**: chat window with a 200 ms open/close transition; full screen without rounded corners when the host reports `fullscreen`.
4. **`WidgetHeader.tsx`**: business name, online status, *"Gặp nhân viên"* button (always visible), minimize button.
5. **`AiNoticeBanner.tsx`**: fixed notice *"Bạn đang trò chuyện với trợ lý AI"*.
6. **`MessageList.tsx` & `MessageBubble.tsx`**: scroll area with auto-scroll; `TypingIndicator.tsx` sits inside it.
7. **`ChatInput.tsx`**: Enter submits the form (no custom key handler, so Vietnamese IMEs work); locked while waiting; 16 px text to avoid iOS zoom.

### `public/embed.js` (Embed Code)
- Reads `data-workspace-id` and its own `src` (`document.currentScript`) to find the widget origin — no hard-coded domain.
- Creates one fixed iframe at the bottom-right: 88×88 px minimized, 432×672 px expanded (capped at 100% of the viewport), full screen when the viewport is narrower than 480 px.
- Styles only its own iframe (no CSS added to the host page), has no dependencies, and does nothing if included twice.

| Message | Direction | Payload | When |
|---|---|---|---|
| `BIZCARE_WIDGET_EXPAND` | widget → host | `{ type }` | On load and whenever the chat opens |
| `BIZCARE_WIDGET_MINIMIZE` | widget → host | `{ type }` | On load and after the 200 ms close animation |
| `BIZCARE_HOST_LAYOUT` | host → widget | `{ type, fullscreen }` | After each widget message and when the viewport crosses 480 px |

The host accepts messages only from the widget origin and its own iframe; the widget accepts messages only from `window.parent`. The widget posts with target origin `"*"` because it cannot know the host domain; the messages carry no sensitive data.

---

## 4. Portal & Inbox (planned — brief §5a, §5c)

### 4.1 Portal for business owners (brief §5a)
| Feature in the brief | Notes for the team |
|---|---|
| Sign up, log in, create a workspace | Required in the demo video (brief §7: a business registers a workspace and embeds the widget) |
| Knowledge upload: documents, URL crawl, edit draft FAQ / `policy.yaml`, index status | Supports UC-02 |
| Agent settings: assistant name, welcome message with AI notice, brand voice, working hours, mandatory-handoff categories, approval thresholds | Would replace the hard-coded `workspaces.ts` |
| Embed code: `<script>` snippet + allowed-domain list | Reuses `public/embed.js`; also shown in the demo video |
| Connect a test fanpage (token encrypted server-side) | Only if the team adds Messenger (not decided) |
| Reports (UC-11) and eval dashboard | UC-11 not in team scope |

### 4.2 Inbox for support staff (brief §5c)
| Feature in the brief | Notes for the team |
|---|---|
| Conversation list by status | Entry point to tickets and traces |
| View tickets; staff update / close them | Needed by UC-04 (the agent can never close a ticket) |
| View the trace of each agent turn (`run_id`) | Brief §5: show agent progress and results of every submitted UC |
| Receive handoffs, read the handoff summary, reply, give control back | UC-05 not in team scope |
| Approval queue: approve / reject / edit then approve | UC-07 not in team scope |

### 4.3 Rules
- Login required; owners use the portal, staff use the inbox; each user only sees data of their own workspace.
- No secrets in the browser. Every portal/inbox endpoint is pending agreement with backend (section 7).

---

## 5. Alignment with Team Use Cases

| Use Case | Widget (in progress, P1-T3) | Portal / Inbox (planned) |
|---|---|---|
| **UC-01** | Sends raw messages; shows the agent's follow-up question when info is missing | Inbox: intent result in the trace |
| **UC-02** | Shows answers with citations (plain text inside `reply` for now) | Portal: knowledge upload · Inbox: retrieved sources in the trace |
| **UC-03** | Asks for order/booking code + phone; shows lookup results | Inbox: tool calls in the trace |
| **UC-04** | Shows ticket IDs returned by the agent | Inbox: staff update / close tickets |
| **UC-06** | Keeps `session_id` across reloads and closed tabs (`localStorage`) | Recognising returning customers is backend work |
| **UC-08** | Only shows replies that passed the reviewer | Inbox: reviewer verdict in the trace |

---

## 6. Embedding the Widget

Businesses paste one line into their website — no hand-written iframe:

```html
<script src="https://<widget-domain>/embed.js" data-workspace-id="YOUR_WORKSPACE_ID" async></script>
```

Local demo (see `demo/README.md`): run `pnpm dev` in `frontend/` and `node demo/serve.mjs` at the repo root, then open http://localhost:5500/moc-mien/ or http://localhost:5500/iron-viet/.

---

## 7. Pending Agreement with Backend
- Portal and inbox API endpoints and payloads.
- Login mechanism and roles (business owner / support staff).
- Public key and allowed-domain check for the widget.
- CORS on `POST /api/chat/message` for the widget origin.
- Who sends the first message of a conversation: the widget builds it today, and the UC-08 reviewer checks the AI notice in the first message.
- How citations (UC-02) and ticket IDs (UC-04) are displayed: plain text inside `reply` today.
