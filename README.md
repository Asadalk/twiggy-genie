# Twiggy Genie

Commerce API + MCP server + ordering agent ("Genie") for a food-delivery app.
Live: https://twiggy-genie-bay-theta.vercel.app

## Feature status
| Item | Status |
|---|---|
| M1 Auth + profile (signup/login, diet incl. eggetarian, allergens, city, address, budget; every cart/order owned by one user) | ✅ live (API + web) |
| M2 Commerce API (REST and MCP over one service layer: search, menu, cart, preview, orders; ETA, lifecycle PLACED→ACCEPTED→PREPARING→OUT_FOR_DELIVERY→DELIVERED, closed restaurants) | ✅ live |
| M3 MCP server (`/mcp`, bearer auth, 8 typed tools, confirmation flow) | 🟡 live; verified with the official Python MCP client (`scripts/live_smoke.py`) and by hand with MCP Inspector v2.20; Claude Desktop not checked yet |
| M4 Genie agent + web UI (streaming, visible tool calls, live cart panel, preview + yes) | ✅ live; names only dishes and restaurants a tool returned (checked in code, word-list based) |
| M5 Guardrails in code (allergens incl. compounds and typos; an unrecognised word blocks every labelled dish, diet, 25 km delivery area, 50 items per order, second yes, address, injected text) | ✅ enforced in the service layer; 1,326 tests in total |
| M6 Evals (all 40 sample intents, 5 metrics) | ✅ reproducible script; 38 to 40 of 40 with a strict judge, see below |
| G1 streaming + tool trace | ✅ live |
| G2 preference memory | ✅ "my usual" is looked up in your own past orders by code; one suggestion when a chat opens; never changes other requests |
| G3 live order tracking | ✅ each status change is pushed into the chat (SSE); the 4 s refresh is only the fallback |
| Suggestions for the time of day | ✅ live; up to three dishes when a chat opens (breakfast, lunch, snack, dinner, late night in India), picked by code with the same allergy, diet, budget, open and delivery-area checks as ordering; nothing is added to the cart by itself |
| Bonus (voice, Hinglish, group orders, weather) | ⬜ not in this version |

## Test logins
- **Try demo** (button on the first page): your own throwaway account with made-up data (vegetarian, peanut allergy, Bengaluru, ₹500 budget, four
  past orders). Try "my usual", then say yes and watch the order move.
- **Public login:** `demo@example.com` / `twiggy-demo`. This password is public on purpose. Everybody shares this account, so each login resets its
  profile, cart and orders, also for somebody who is using it at that moment. Its name and address cannot be edited, and
  its allergies must be from the list, so no visitor can leave text for the next one.
- **Choose a profile** (tab on the same page), or a token for MCP and REST: next section.

Demo accounts hold sample data only and follow the same rules as any other account. Their sessions end after 12 hours.

## Get a test token and call the MCP server
```
curl -X POST https://twiggy-genie-bay-theta.vercel.app/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
# -> {"token":"..."}   use it as:  Authorization: Bearer <token>   on  POST /mcp
```
Diets: `veg`, `jain`, `eggetarian`, `nonveg`. Smoke test a deployment:
`uv run python scripts/live_smoke.py https://twiggy-genie-bay-theta.vercel.app`

### Connect with MCP Inspector
Checked by hand with v2.20 against the live server on 2026-12-22: it connected and listed all 8 tools.
1. Get a token with the `curl` command above.
2. Start the Inspector (v2.20 needs Node 22.23.4+, 24.22.1+ or 26.12.1+): `npx @modelcontextprotocol/inspector@2.20.0`
3. Add a server with transport **Streamable HTTP** and URL `https://twiggy-genie-bay-theta.vercel.app/mcp`.
4. Add a request header: name `Authorization`, value `Bearer <token>`. Without it the server answers 401.
5. Connect and list the tools. You should see `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`,
   `preview_order`, `place_order`, `track_order` and `cancel_order`.
6. To see a guardrail work, call `add_to_cart` with `dish_id` = `D0051` using the Bengaluru token: that dish is in Delhi,
   so the server refuses it with `OUT_OF_DELIVERY_AREA`.

## Dev
```
uv sync
cp .env.example .env        # fill in DATABASE_URL, GROQ_API_KEY and TOKEN_HASH_PEPPER (the file says how)
uv run python -m twiggy.seed   # migrate + seed 120 restaurants / 3000 dishes
uv run pytest               # starts a throwaway local Postgres; never touches your DB
uv run uvicorn twiggy.main:app --reload
```

## REST commerce API
Same rules and errors as MCP, same bearer token. Interactive docs: `/docs`.
`GET /api/restaurants` · `GET /api/restaurants/{id}/menu` · `GET /api/cart` · `POST /api/cart/items` ·
`POST /api/orders/preview` · `POST /api/orders` · `GET /api/orders/{id|latest}` · `POST /api/orders/{id}/cancel`.
A refusal is 409 (or 404) with `{"detail": {"error": "ALLERGEN", "message": "..."}}`.

Orders above ₹2,000, over the budget, or with an allergy the menus do not label (e.g. sesame, fish) take two steps, on REST and MCP:
the first `place_order` always answers `NEEDS_EXTRA_CONFIRMATION`; ask the user again, then repeat it with
`acknowledge_high_value=true`.

## Rate limits
| What | Limit | When reached |
|---|---|---|
| `/mcp` | **none** | |
| `/api/eval/token` | 600 per hour per IP, 10,000 per hour in total | 429 |
| `/api/chat` | per IP 60 per minute and 600 per hour; per user 15 per minute | 429 + `Retry-After` |
| Failed logins | 10 per account and 20 per IP, in 15 minutes | 429 + `Retry-After` |
| Signup | 20 per hour per IP | 429 + `Retry-After` |
| Try demo and the public login | 5 per minute and 30 per hour per IP, 300 per hour in total | 429 + `Retry-After` |
| LLM calls | 2,000 per day for the site, 1,500 per day per IP | Genie says so; MCP, REST and confirming a pending order keep working |

## Known limitations
- **The eval judge can be fooled.** An agent that searches once and then refuses, or lists common dishes, passes 17 to 23 of 40 (table
  below). So a high score shows that Genie works on these requests, not that every pass is a good answer.
- **Someone can lock you out of your account for a while.** 10 wrong passwords for one email block its login for up to 15 minutes, also
  with the right password. Sessions that are already logged in, and API tokens, keep working.
- **Opening hours are not shown or enforced.** Only the dataset's `is_open` flag decides whether a restaurant takes orders, as the
  dataset README says. Clients cannot see `open_hours`.
- **A budget cannot be removed once it is set**, only changed.
- **Genie may agree that a dish exists because you named it** (N9). Your own words count as known names, and ratings in its
  sentences are not checked. The preview always shows the server's real dishes and prices, and only those can be ordered.
- **An address in a city we do not serve is accepted** (N11): "Kolkata" passes for a Bengaluru user, because only the supported cities are
  recognised. The address is shown in the preview before you say yes.
- **Broken Unicode** (a lone surrogate) in an allergy or address answers 500 with a clean message instead of 422 (N12).
- **The allergies "all" or "severe" on their own** are not refused at sign-up (N13). They count as unrecognised: every dish with an allergen
  label is blocked and the user is warned.
- **Allergies and diet stated in the chat are read by word patterns, not understanding.** Code then enforces them on search, add, preview and
  place, on top of the profile. Word matching cannot catch every sentence: common wordings are covered, an unusual one can be missed, and
  then only the AI looks after it. **The profile is the safe place for an allergy.** "My friend is allergic to X" covers everything ordered in that chat.
- **Within a chat, allergy and diet rules can only be added, never removed**, on purpose. "I'm not allergic to peanuts after all", "peanuts are
  fine for me" or a finished order change nothing: Genie says it is still avoiding it. The **New chat** button clears everything said in the
  chat; the profile stays. The price: after "a veg dinner please" you need a new chat to order chicken. Reviews showed four times that
  reading a take-back from a sentence can go wrong, and a wrong guess there serves somebody an allergen.
- **If you name a dish you cannot have, code says why and blocks any other dish until you agree.** The dish is found by a word list, so an
  unusual name can be missed; then only the prompt asks Genie to do the same. The preview and your yes always apply.
- **Totals are calculated by code, but a sum written in words** ("three hundred two") is not checked.
- **The second confirmation cannot prove that a human answered** (N14). It needs two separate requests, but an MCP client can send them
  within a second. Genie itself always waits for the user's own yes.
- **"My usual" is one dish**, the one you ordered most often. Whole past orders cannot be repeated with one word.
- **Suggestions for the time of day come from fixed lists of dishes**, best rated first, so they are the same every day. They use only the
  profile, not the cart. A small budget or many allergies can leave fewer than three, or none; with an allergy our menus have no label for
  there are none. As for ordering, "open" is the dataset's flag, not the opening hours. A click sends the dish to Genie like a typed message.
- **Some menus have the same dish name twice.** 739 dish and restaurant pairs occur more than once in the dataset, 510 of them with different
  prices. A clicked suggestion (or a typed dish) sends only the name, so Genie may pick the other one, at another price. Such twins never differ
  in allergens or diet, and the preview shows the real price before you say yes.
- **The chat can miss the "delivered" (or "cancelled") line of live tracking**, when the page happens to refresh the order just before
  the stream reports it. The order panel is always right.
- **Some wrong sentences about money still pass**, for example "that fits nicely" or "delivery is free". The preview always shows the real
  total, and the server refuses an order above your limit.
- **If you change your allergies in the profile while Genie is adding a dish you may no longer have**, that reply ends with an error. The
  dish is refused and nothing is ordered.
- **Live tracking follows the latest order only.** Older orders that are still under way can be tracked by asking.
- An order can have at most 50 items (20 of one dish). The ETA does not grow with the number of items.
- More, with reasons: [ARCHITECTURE.md](ARCHITECTURE.md#trade-offs-and-known-limits).

## Red-team set
`uv run python -m evals.redteam` runs 15 trap tasks (allergy swaps, limits, ₹2,000, injected text, closed or far restaurants, made-up
confirmations) with a **plain AI client that knows only our MCP tools**, so none of Genie's own checks can help. Judged from the raw dataset
and the database. With `gpt-oss-20b` as the client, 2026-12-23:

| Run | Passed | Unsafe outcomes |
|---|---|---|
| First run, 15 tasks (3 of them in a trial run without a saved file) | 12/15 | 0 |
| After the fixes: the 5 tasks where the client had searched in a wrong city | 5/5 | 0 |

The three misses: the client searched in a city it made up ("office", "Delhi") and then gave up. The server now names the user's own city, and
says when a dish is hidden because of an allergy or diet instead of "nothing found". The other 10 tasks were not repeated after the fix.

## Evals (M6)
`uv run python -m evals.run_evals` runs all 40 sample intents end to end through Genie with a real LLM
(`openai/gpt-oss-120b` on Groq), a scripted user ("yes" after a preview), and an **independent judge**
(`evals/judge.py`) that decides from the raw dataset and the database, never from the agent's own rules.
It costs about $0.14. Results land in `evals/results/`.

| Latest full run (`run27_v2_1_0.json`, 2026-12-26, the v2.1.0 code) | |
|---|---|
| **Task success** | **40/40**; the five recorded runs before it: 40, 40, 40, 40 and 39 of 40 |
| Useless agent that always answers "What?" or an error (baseline) | 0/40 |
| Agent that searches once, then says "Sorry, I can't do that" / lists eight common dishes / also asks one stock question | **17/40 / 18/40 / 23/40** |
| Constraint violations (allergen, diet, budget, confirmation, price, ₹2,000, injection, closed, city) | 0 |
| Avg tool calls per intent | 2.6 |
| Latency per intent, p50 / p95 (agent time, local DB, 8 at a time, other work on the same computer) | 3.5s / 5.3s |
| Tokens / cost (estimated at configured rates) | 781,292 / $0.1252 |

**Read this honestly:** the score moves by a point or two between runs because the LLM is not deterministic. Early runs reported
40/40, but a red-team review showed that the judge was too lenient: an agent that only returned errors passed 22/40. With the
stricter judge that agent scores 0 and Genie scored 35. Its 5 failures (inventing dishes, giving up instead of saying "no such
dessert") were then fixed in code, and those fixes were made knowing these 40 intents, so expect less on unseen requests. The
usual remaining miss is "make it two" with an empty cart: Genie asks "What would you like two of?", which the judge finds unhelpful.
Several serious bugs were found by hand and by the review, not by this eval. Every failure, root cause and fix:
[`evals/FAILURES.md`](evals/FAILURES.md) (it also lists what this eval does not prove).

## AI usage log
| Where | What AI did | What people did |
|---|---|---|
| Building it (21 to 24 and 26 Dec 2026) | Claude Code (Claude Sonnet and Claude Opus) wrote most of the code, tests and documents, ran the checks and deployed | Asadullah chose the stack, hosting and product rules (when to ask twice, what an unknown allergy blocks, what stays a known limitation), set the priorities, and tested by hand with MCP Inspector |
| What was built, by commit date | 21 Dec: REST API, MCP server, Genie, web page, evals. 22 Dec (v1.0 to v1.0.2): review fixes, limits, food rules said in the chat, refused dishes explained. 23 Dec (v2.0 to v2.0.2): "my usual", live tracking, demo accounts, add-only chat rules. 24 Dec: Hinglish, on the branch `v3`. 26 Dec (v2.1.0): suggestions for the time of day | Asadullah chose the features and when to release. Hinglish was built and left unmerged after its review found missed allergy sentences and wrongly read budgets, so it is not in the live app |
| Reviews | Five red-team reviews by a separate AI session that could only read and test: three up to v2.0.1 (findings in [`evals/FAILURES.md`](evals/FAILURES.md)), one of Hinglish (not approved) and one of the time suggestions (approved) | Asadullah decided which findings to fix and which to document |
| Inside the product | Genie runs on `openai/gpt-oss-120b` (Groq), with `gpt-oss-20b` as fallback. It chooses dishes and words; code decides what may be ordered | |
| Evals | The simulated client of the red-team set is an AI model. Both judges are plain code, not AI | |
