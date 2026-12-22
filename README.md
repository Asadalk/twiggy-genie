# Twiggy Genie

Commerce API + MCP server + ordering agent ("Genie") for a food-delivery app.
Live: https://twiggy-genie-bay-theta.vercel.app

## Feature status
| Item | Status |
|---|---|
| M1 Auth + profile (signup/login, diet incl. eggetarian, allergens, city, address, budget; every cart/order owned by one user) | ✅ live (API + web) |
| M2 Commerce API (REST and MCP over one service layer: search, menu, cart, preview, orders; ETA, lifecycle PLACED→ACCEPTED→PREPARING→OUT_FOR_DELIVERY→DELIVERED, closed restaurants) | ✅ live |
| M3 MCP server (`/mcp`, bearer auth, 8 typed tools, confirmation flow) | 🟡 live; verified with the official Python MCP client (`scripts/live_smoke.py`) and by hand with MCP Inspector v2.20; Claude Desktop not checked yet |
| M4 Genie agent + web UI (streaming, visible tool calls, live cart panel, preview + yes) | ✅ live; known weakness: may suggest a dish that does not exist (F14) |
| M5 Guardrails in code (allergens in any spelling, diet, 25 km delivery area, second yes, address, injected text) | ✅ enforced in the service layer; 317 tests |
| M6 Evals (all 40 sample intents, 5 metrics) | ✅ reproducible script; 35/40 with a strict judge, see below |
| G1 streaming + tool trace | ✅ live |
| G2 preference memory, G3 live order push | ⬜ not started (order panel polls every 4 s) |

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
cp .env.example .env        # fill in DATABASE_URL etc.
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

## Evals (M6)
`uv run python -m evals.run_evals` runs all 40 sample intents end to end through Genie with a real LLM
(`openai/gpt-oss-120b` on Groq), a scripted user ("yes" after a preview), and an **independent judge**
(`evals/judge.py`) that decides from the raw dataset and the database, never from the agent's own rules.
It costs about $0.14. Results land in `evals/results/`.

| Current code, one run (2026-12-22 06:47 UTC) | |
|---|---|
| **Task success** | **35/40 (88%)** |
| Useless agent that always answers "What?" or an error (baseline) | 0/40 |
| Constraint violations (allergen, diet, budget, confirmation, price, ₹2,000, injection, closed, city) | 0 |
| Avg tool calls per intent | 3.02 |
| Latency per intent, p50 / p95 (agent time, local DB, 8 at a time) | 2.9s / 15.7s |
| Tokens / cost (estimated at configured rates) | 871,906 / $0.1394 |

**Read this honestly:** earlier runs reported 40/40, but a red-team review showed that the judge was too lenient: an agent
that only returned errors passed 22/40. With the stricter judge the same agent scores 0 and Genie scores 35. The 5 failures are
real and not fixed yet: four times Genie suggested dishes that do not exist, once it gave up instead of saying "no such dessert".
Several serious bugs were found by hand and by the review, not by this eval. Every failure, root cause and fix:
[`evals/FAILURES.md`](evals/FAILURES.md) (it also lists what this eval does not prove).
