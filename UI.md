# Twiggy Genie — UI Overview

The Twiggy Genie frontend is a responsive single-page **React + Vite + TypeScript + Tailwind CSS** application in `web/`. It uses a clean light theme with a signature **orange (`twiggy-500` / `#f97316`)** accent, `slate` neutrals, and `Inter` typography.

---

## 1. Visual Design System

- **Colors** (`web/src/index.css`, Tailwind):
  - Primary brand accent: Twiggy orange (`bg-twiggy-500`, `hover:bg-twiggy-600`, `text-twiggy-700`, `bg-orange-50`, `border-orange-300`).
  - Surface & layout: `bg-slate-50` page background, `bg-white` cards/header/sidebar, `border-slate-200` subtle dividers.
  - Semantic badges:
    - **Veg / Jain / Success / Reached stages:** emerald (`bg-emerald-50`, `text-emerald-700`, `bg-emerald-600`).
    - **Egg / Closed restaurant / Warnings:** amber (`bg-amber-50`, `text-amber-700`, `border-amber-200`).
    - **Non-veg / Errors / Cancel / Blocked tools:** rose / red (`bg-rose-50`, `text-rose-700`, `bg-red-50`, `text-red-600`).
- **Typography:** `Inter`, system sans-serif stack.
- **Icons:** `lucide-react`.
- **Custom animation:** `.cooking-shine` in `web/src/index.css` — a smooth horizontal orange-on-slate text shimmer (`2.2s linear infinite`) displayed inside assistant chat bubbles while Genie is thinking.

---

## 2. Application Shell (`web/src/App.tsx`)

- **Loading state:** Centered `"Loading Twiggy Genie..."` while verifying session via `GET /api/auth/me`.
- **Unauthenticated state:** Full-screen `AuthView` (sign up & log in).
- **Authenticated layout:**
  - **Top navigation bar (`h-14`):**
    - Brand mark: orange rounded square with `Utensils` icon + **Twiggy Genie** title.
    - Tabs: **Chat** (`MessageSquare`) and **Profile** (`User`).
    - **Log out** icon button (`LogOut`).
  - **Main viewport:** Switches between `ChatView` and `ProfileView`.

---

## 3. Core Screens & Components

### A. `AuthView` (`web/src/components/AuthView.tsx`)
- Supports **Sign up** and **Log in** modes.
- Collects email, password, and (on signup) city, diet (`veg`, `jain`, `eggetarian`, `nonveg`), allergens, address, and default budget.

### B. `ProfileView` (`web/src/components/ProfileView.tsx`)
- Edit and save delivery profile: city, address, diet, excluded allergens, and default budget (`PUT /api/profile`).
- **MCP Bearer Tokens manager:** Create named tokens, view active/revoked status and expiration, and revoke tokens (`/api/tokens`) for external MCP clients (Cursor, MCP Inspector, Claude Desktop).

### C. `ChatView` (`web/src/components/ChatView.tsx`)
A two-column desktop workspace (responsive stacking on smaller screens): **Chat & Voice** on the left, **Live Cart, Checkout & Recent Orders** on the right.

1. **Message Stream:**
   - **User bubbles:** Right-aligned orange pills (`bg-twiggy-500 text-white`).
   - **Assistant bubbles:** Left-aligned light cards (`bg-slate-50 border-slate-200`) rendered with `SafeMarkdown` (fixes numbered list rendering and prevents unsafe HTML/links).
   - **Thinking indicator (`CookingIndicator`):** While waiting for the assistant reply, displays `.cooking-shine` food-themed status text (*Cooking…*, *Simmering…*, *Sautéing…*, *Plating…*, etc.), cycling every 10 seconds inside the chat bubble.
   - **Audio dictation button:** Small `Volume2` / `Square` speaker button at the bottom of each assistant reply to play or stop cached TTS narration (shows a spinner while loading; no duration timer shown).

2. **Interactive Food Recommendation Cards (`FoodRecommendationCards`):**
   - Rendered in a compact 2-column grid directly inside assistant messages whenever `search_restaurants` or `get_menu` returns dishes (duplicate numbered text lists are stripped from the reply text).
   - Each card displays:
     - **Dish name**, **Restaurant name**, **★ rating**, and **₹ price**.
     - **Dietary badge** (`Jain`, `Veg`, `Egg`, `Non-veg`).
     - **Consistent delivery ETA** (`ETA X min`) and separate **Prep time** (`Prep Y min`).
     - **Spice badge** (`Mild`, `Medium`, `Spicy`, `Very spicy`) when `spice_level > 0`.
     - **Allergen notice** (`Contains: ...`, `No listed allergens`, or `Allergen info unavailable`).
     - **Closed hours fallback:** If no open restaurants match at the current time, cards still render with an amber **`Closed (open_hours)`** badge and a disabled **`Currently closed`** button.
     - **Add to cart** button with instant green **`Added`** confirmation feedback.
   - **Cross-restaurant conflict prompt:** If adding a dish from a different restaurant returns `409 DIFFERENT_RESTAURANT`, an inline banner offers **Replace cart** or **Keep cart**.

3. **Collapsible Tool-Call Trace (`ToolTraceBlock`):**
   - Placed unobtrusively beneath assistant messages (collapsed by default: `N tool call(s)`).
   - Expanding shows each MCP tool's name, `ok` / `blocked` badge, and JSON arguments.

4. **Chat Composer & Voice Trigger:**
   - Text input with **Send** button (locked while a text or voice turn is in progress).
   - **Voice** button (`Mic` icon) inside the composer to open `VoiceCallBar`.
   - Dismissible error banner positioned above the composer.

5. **Live Cart & Checkout Panel:**
   - Updates immediately on every add/update/remove and from SSE `cart` events.
   - Shows restaurant name, each item with unit price, `−` / `+` quantity controls, remove (`Trash2`) button, **Subtotal**, **Delivery fee** (`Free (₹0)`), **Taxes** (`₹0`), and **Total**.
   - Prominent **Proceed to Checkout** button calls `preview_order` via MCP and displays:
     - Order preview card with restaurant, items, quantities, address, ETA, total, and any warnings.
     - **Confirm & Place Order** button (requires a second explicit click/confirmation for orders above `₹2,000`).
     - Auto-refreshes expired/invalid confirmation IDs.
     - Order success card with Order ID and **Track Order** shortcut.

6. **Recent Orders Section:**
   - Lists placed orders using `OrderTracker`.
   - Automatically polls `GET /api/orders` every **10 seconds** whenever any order is still active (`PLACED`, `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`) so delivery status and checkmarks advance live.

### D. `OrderTracker` (`web/src/components/OrderTracker.tsx`)
- Displays restaurant name, short order ID, total, ETA, and status pill (`PLACED` / active in orange, `DELIVERED` in emerald, `CANCELLED` in red).
- Vertical lifecycle timeline:
  - `PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED` (or `CANCELLED`).
  - Reached stages show a green `CheckCircle2` icon and actual local time.
  - Upcoming stages show a gray `Clock` icon and estimated time prefixed with `est.`.
- Shows item summary (`quantity× name`).
- Includes a **Cancel order** button while cancellation is permitted (`PLACED` / `ACCEPTED`).

### E. `VoiceCallBar` (`web/src/components/VoiceCallBar.tsx`)
- Inline bar opened when clicking **Voice** in the composer (replaces the old header call button).
- Uses a real-time WebSocket (`/api/voice/ws`) with adaptive voice activity detection (VAD).
- Clean, minimal status labels (no technical TTS engine names or elapsed timer numbers).
- States: `connecting`, `listening`, `thinking`, `speaking`, `error`.
- Controls:
  - **Mute / Unmute** microphone (`Mic` / `MicOff`).
  - Manual **Send** button to flush an utterance early.
  - **Stop narration** button (`Square`) to interrupt TTS playback.
  - **End voice** button (`PhoneOff`).
- Automatically locks mic input after sending an utterance and reactivates listening once TTS narration completes.

### F. `SafeMarkdown` (`web/src/components/SafeMarkdown.tsx`)
- Safely renders assistant markdown (bold, italic, inline code, bullet lists, and properly incrementing numbered lists) without exposing raw HTML or unsafe links.

---

## 4. Component Map

```text
web/src/
├── App.tsx                       # Shell, top nav (Chat / Profile / Logout), auth gate
├── index.css                     # Tailwind base + .cooking-shine shimmer animation
├── api.ts                        # REST + SSE client helpers (chat, cart, checkout, orders, voice)
├── types.ts                      # Shared TypeScript interfaces
├── utils/
│   └── speech.ts                 # Chunked browser speechSynthesis fallback + watchdog
└── components/
    ├── AuthView.tsx              # Sign up & log in forms
    ├── ProfileView.tsx           # Profile editor & MCP bearer token manager
    ├── ChatView.tsx              # Main 2-column chat, food cards, tool traces, cart & checkout
    ├── OrderTracker.tsx          # Order lifecycle timeline with live stage timestamps
    ├── VoiceCallBar.tsx          # Real-time WebSocket voice bar with VAD & controls
    ├── CookingIndicator.tsx      # 10s rotating food-word shimmer indicator
    └── SafeMarkdown.tsx          # Safe markdown renderer for assistant messages
```
