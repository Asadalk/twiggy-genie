# Architecture

## One-paragraph summary
A single FastAPI app (deployed on Vercel, Postgres on Neon) exposes the same commerce **service layer** three ways:
a REST API, a remote **MCP server** (Streamable HTTP at `/mcp`), and the **Genie** chat agent (SSE at `/api/chat`)
which calls the very same MCP tools in-process. Every safety rule lives in the service layer, so it holds
whatever client, or however fooled an LLM, is on the other side.

## Diagram
```
 Claude Desktop / Cursor / hidden-test client                  Genie web UI (web/, plain JS)
        │  MCP over HTTP, Bearer token                               │  SSE, Bearer token
        ▼                                                            ▼
  ┌───────────── FastAPI app (twiggy/main.py) ───────────────────────────────────┐
  │  /mcp  BearerAuth middleware ──► FastMCP tools (mcp_server.py, typed schemas) │
  │  /api/chat ─► agent.py (Genie loop + code gates) ─► same MCP tools (in-process)│
  │  /api/*  auth, profile, eval/token, search, menu, cart, orders (api.py)       │
  └───────────────────────────────┬───────────────────────────────────────────────┘
                                  ▼
             tools.run_tool: transaction + audit row + structured log (one request id)
                                  ▼
        service.py  ◄── THE CHOKE POINT: I1–I10 enforced here ──► rules.py, pricing.py,
                                  │                                lifecycle.py, sanitize.py
                                  ▼
                       Postgres (Neon): users, api_tokens, restaurants, dishes,
                       carts, cart_items, confirmations, orders, order_items, tool_audit
```

## Request flow: placing an order
1. `search_restaurants` / `get_menu`: server hides every dish that violates the user's diet or allergens.
2. `add_to_cart`: re-checks the dish (diet, allergens, delivery distance, restaurant open) before touching the cart. Cart version bumps.
3. `preview_order`: re-validates the whole cart (profile may have changed), enforces the user's limit, then stores a
   **confirmation** bound to (user, exact cart contents+prices, total, delivery address), valid 5 minutes, single use. Every
   preview attempt, even a refused one, cancels the user's older confirmation.
4. User says yes. `place_order(confirmation_id)` runs in one transaction: `SELECT … FOR UPDATE` the confirmation
   (user must match), then checks unused → unexpired → restaurant within delivery distance and still open → dishes still
   allowed → cart hash and address unchanged → total unchanged → second confirmation done, if one is needed. Then it inserts the order, marks the
   confirmation used, clears the cart. `orders.confirmation_id` is UNIQUE, a second belt against double orders.

## Data model (sql/)
- `users` (diet ∈ veg/jain/eggetarian/nonveg, allergens text[], city, address, budget_paise), `api_tokens`
  (HMAC-SHA256 hash only; kinds web/mcp/eval; expiry).
- `restaurants` (`description` = sanitised text clients may see; `description_raw` kept for audit only;
  `is_open` is the authoritative open flag), `dishes` (price in **paise**).
- `carts` (one per user, single restaurant, `version`), `cart_items`, `confirmations`, `orders` + `order_items`
  (names/prices snapshotted at order time). Order status is **derived** from `placed_at` + elapsed time
  (`lifecycle.py`), only `CANCELLED` is stored.
- `tool_audit` (every tool call incl. failures, no tokens; `request_id` joins the calls of one message), `eval_token_events` and `usage_counters` (rate limiting).

## Guardrails and where they live
| Invariant | Enforced in | Proven by |
|---|---|---|
| I1 no order without valid, unexpired, single-use confirmation for this user and cart | `service.place_order` | `tests/test_confirmation.py` (missing, wrong user, expired, reused, cart changed, concurrent) |
| I2/I3 allergen + diet, fail-closed | `rules.check_dish`, called in search, menu, add, preview, place; all spellings, plurals and ingredients are normalised in `allergens.py` | `test_rules.py` (every dataset dish × every spelling), `test_guardrails.py`, MCP e2e |
| Unknown allergy (e.g. sesame, and fish, which the dataset does not tag) | dishes naming it are blocked; warning on search, menu, cart, preview; needs the second yes | `test_unknown_allergen_warns…` |
| Address text matches the profile city, and is the one shown in the preview | `address.py`; signup, profile edit, preview and place | address tests in `test_mcp_e2e.py` |
| I4 closed restaurants | add, preview **and** place (re-read at place time) | `test_closed_restaurant_blocks_add_preview_and_place` |
| I5 per-user isolation | every query scoped by `user["id"]`; "not found" ≡ "not yours" | `test_users_are_isolated…` |
| I6 second yes: > ₹2,000, over budget, or an allergy we cannot verify | two separate steps: the first `place_order` is always refused and recorded (`confirmations.extra_asked_at`, `extra_reasons`: a reason that appears later is asked again); `acknowledge_high_value` counts only in a later request | `test_flag_on_the_first_call…`, `test_simultaneous_flagged_calls…`, `test_agent.py`, MCP e2e |
| I7 injected text | descriptions and names sanitised at seed (layer 1; `name_raw` is kept so allergen and diet rules still see every word), structured outputs, prompt rule, and server rules ignore text entirely | `test_sanitize.py`, MCP e2e injection test |
| At most 50 items per order, 20 of one dish | `service.add_to_cart` and `_validate_for_order` (preview **and** place) | "fifty items" tests in `test_guardrails.py` |
| I8 idempotent place, cancel rules | UNIQUE confirmation_id + row lock; `lifecycle.can_cancel` | concurrency + cancel tests |
| I10 delivery area: restaurant ≤ 25 km from the user's address | add, preview **and** place (`service._check_delivery_area`); `view_cart` flags it | I10 tests in `test_guardrails.py`, MCP e2e |
| I9 money exact | integer paise everywhere; preview total == charged total | `test_pricing.py`, confirmation tests |

### Genie-only gates (`agent.py`), on top of the server's
G1 "yes" places exactly the preview it answers: Genie's message carries its confirmation id (`confirmation_id` in the `done` event), the
client sends it back on that message, and only this id can be placed. If the cart, the address or the preview changed in another tab or
MCP client, nothing is placed: the new total is shown and asked again. "Clear yes" is a fixed list of phrases, directly after our
question. A clear yes bypasses the LLM. Any other message cancels the shown preview in the database **before** the LLM is called (also when
the rate limit refuses the message), so an AI failure cannot lose a "no"; a plain "no" is answered by code. G2 the
high-value flag is hidden from the model and set by code. G3 a preview is always made and rendered from server numbers.
G4 the user's stated spending limit is enforced by code. G5 clients can only send user/assistant text (no forged
system/tool messages). G6 names (`grounding.py`): each sentence is held back until its dish and restaurant names are found in a
tool result or earlier in the conversation; otherwise the draft is sent back (at most twice) and then code answers with
real dishes. G7 at most 5 searches per message (3 if nothing is found), then a plain "I couldn't find it".

Chat rules (`restrictions.py`): allergies and diet from the user's messages are read by code. Within a chat they can only be added: there is no
code that removes one, whoever it is for and whatever is said or ordered later. `chat_turn` puts them on the user object, and `tools.execute`
merges them into the profile it has just read (`tighten`, which can only make it stricter). No tool argument carries them, so MCP clients see
no change. A message that sounds like a take-back gets a fixed answer: still avoided, "New chat" clears it. The rules live only in the page's
chat history (`memory` on Genie's last reply), so an empty history is a clean start; a reply still on its way is dropped with the old chat.

Hinglish (`hinglish.py`): Hindi puts the food before the "nahi", so the English patterns cannot read it. A sentence becomes a list of words;
from "nahi khata", "se allergy" or "mat dalna" the reader walks back and collects the foods in front of it. If no pattern fits but an
allergen stands next to a "no" or sickness word and the sentence asks for nothing, it is blocked. The result goes into the same add-only
rules. Yes and no are fixed lists of whole messages: "acha", "hmm" and "haan mat karo" are not a yes. "do" is both "two" and "give"; code
passes its reading to the AI as a hint, and the preview shows the quantity before anything is ordered.

Refused dishes (`refusals.py`): when the message names a dish the user cannot have (allergy, diet, closed, above their limit, not sold in their
city), code writes the reason and answers every `add_to_cart` for a different dish with `ASK_FIRST`. It is allowed again when the user agrees to a
dish Genie named, names one, or makes a new open request ("something spicy"). "why?" or "no" is not agreement: the reply's `memory.offer` keeps
the question open. This is Genie's own gate; the MCP tools did not change.

"My usual" (`usual.py`): the dish the user ordered most often, read from `orders` when they say it, so nothing new is stored. It is checked again
for allergy, diet, distance and closing, then goes through the normal add, preview and yes. A plain "my usual" needs no AI call; with a change ("but
make it two") the AI gets the exact dish id. If it cannot be had, the refused-dish rule above applies. It never influences other requests.

Money (`sums.py`): the AI may repeat a tool's price. A sentence with a total, a calculation or "fits your limit" is replaced by a line that code
calculated, before it is shown.

G8 long chats (`memory.py`): the LLM sees the last 30 messages. The spending limit and the user's own sentences about what they must not eat are
returned as `memory` in the `done` event, and the client sends them back on that message. So the page can send only the end of a long chat
(`toSend` in `app.js`), and nothing the server needs is lost. These sentences reach the LLM as user text, never as system text. Clients may
also send the whole chat.

### Live tracking
`GET /api/orders/{id}/events` streams one event per status change, the current status first, and ends when the order is final. Status is derived
from timestamps, so the stream only looks every 3 seconds and compares. It closes after 240 s, because the host stops a function at 300 s; the page
connects again and shows only what is new. SSE instead of WebSocket: the traffic goes one way, and it is the same mechanism as the chat. The
lines are written by code and are not part of the chat history, so a "yes" still answers Genie's last question.

### Demo accounts (`demo.py`)
Ordinary accounts with sample data: no extra rights and no special path through the rules. Their past orders are plain rows without a confirmation
id. The shared login is reset inside one transaction that takes the user row lock first, like every tool call.

### Following one request
Every HTTP request gets an id (`trace.py`): it is in the `X-Request-Id` header, in each log line and in `tool_audit.request_id`. A chat message also
logs its AI calls, cost and time. Tokens, message text and query strings are never logged.

### Errors and limits
Clients only ever see our own messages. Any other exception becomes `INTERNAL_ERROR` with a reference that finds the real
error in the server logs (`errors.internal_error`; MCP, REST and chat; `test_clean_errors.py`). Rate limits (`limits.py`, numbers in
the README) are counted in Postgres because serverless instances share no memory. They are per IP because tokens are free.
`/mcp` has none: it costs no LLM money and clients call it in bursts.

## Ask vs act (Genie)
Act when a cuisine/dish/mood plus constraints is enough to find something: pick the single best-rated safe match, add
it, preview it (the user can say no). Substitute the closest dish if the exact one is unavailable, saying so. Ask
exactly **one** question only when the request cannot be searched at all ("something nice") or points at nothing
("make it two" with an empty cart). Never ask what a tool can answer; never hand back a menu.

## Trade-offs and known limits
- **Serverless:** MCP is stateless (no sessions); order progress is computed from timestamps, not timers; Genie's
  conversation state lives in the client plus the DB (cart, pending confirmation, audit log).
- **Raw MCP clients can still be fooled on soft rules.** The server cannot know a user's spoken limit or whether the
  user really said yes; it enforces what it can know (profile, cart hash, expiry, single use, extra-confirmation flag).
  For orders needing a second yes the server forces two separate requests, but a client LLM can still send the second one
  without asking anybody. Genie closes this by code; for other clients no server can prove that a human spoke.
- **Cold start:** loading the app takes about 2 s, nearly all of it the MCP and FastAPI libraries. Left as it is: a ping to keep it warm would hide
  it rather than fix it.
- **`is_open` flag over opening hours:** the dataset README says only `is_open: false` blocks orders; enforcing clock
  hours would close 108 restaurants at 3 AM IST. `open_hours` is stored but not returned to clients.
- **A budget can be changed but not removed** (`PATCH /api/me` treats null as "not sent").
- **No secret, no start:** `TOKEN_HASH_PEPPER` has no default; a missing or short one stops the app (`test_config.py`).
- **The ETA ignores the number of items** (longest prep time + travel), so 50 dishes promise the same time as one.
- **Location is the city centre** (the token endpoint only receives a city). ETA = max prep + haversine / 20 km/h.
  So today the 25 km limit separates cities (every restaurant is ≤ 12.2 km from its city centre, the nearest two cities
  are 121 km apart) but cannot catch a long trip inside one city. It would once addresses have real coordinates.
- **The name check is a word list**, not understanding. An invented name without any food or venue word can slip through; it
  cannot be ordered, because `add_to_cart` needs a real dish id. History comes from the client, so a user who forges an
  earlier reply can make Genie repeat their own words to themselves.
- **Login lockout:** failed logins count per email, so a stranger can block an account's login for up to 15 minutes. Counting per email and
  IP would fix that but lets an attacker with many addresses guess more often. Accepted for now.
- **The eval judge accepts some useless agents** (17 to 23 of 40, see README): it checks that a search happened and that a refusal gives a
  reason, not that the refusal was necessary.
- **Allergy words:** labels, compounds and common typos are read in `allergens.py`. A word we do not recognise blocks every dish with any allergen
  label; the 875 dishes without a label stay possible after a warning and a second yes.
- **Spending limits are read by rules** (`spending.py`): the limit is the total including delivery. An unusual phrasing can be missed; a limit the
  LLM reads from the user's own number is then kept for the chat.
- **A chat client that does not send `confirmation_id` back can never order**: it is shown the preview again each time (fail closed).
- **People behind one network share the per-IP limits**, and windows are fixed, so a burst across a boundary can reach twice the limit.
- **Sanitiser is heuristic** (regex on instruction-like sentences). It is only layer 1; a missed phrase is still
  harmless because behaviour never depends on free text.
- `/api/eval/token` is public by contract; abuse is limited by per-IP/global hourly caps (in Postgres) and 45-day
  token expiry. A determined attacker can still create users; each is isolated and cheap.
- Free-tier dependencies (Vercel Hobby, Neon, Groq) must stay valid until 31 Jan.
