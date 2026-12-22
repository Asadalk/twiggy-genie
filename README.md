# Twiggy Genie

Commerce API + MCP server + ordering agent ("Genie") for a food-delivery app.
Live: https://twiggy-genie-bay-theta.vercel.app

## Feature status
| Item | Status |
|---|---|
| M1 Auth + profile (signup/login, diet incl. eggetarian, allergens, city, address, budget; every cart/order owned by one user) | 🟡 API live; web signup/login/profile UI built, not yet deployed |
| M2 Commerce API (filters, ETA, carts, lifecycle PLACED→ACCEPTED→PREPARING→OUT_FOR_DELIVERY→DELIVERED, closed restaurants) | ✅ live (name search, plural/cuisine-aware dish search: deploy pending) |
| M3 MCP server (`/mcp`, bearer auth, 8 typed tools, confirmation flow) | 🟡 live; verified with the official Python MCP client (`scripts/live_smoke.py`) and by hand with MCP Inspector v2.20; Claude Desktop not checked yet |
| M4 Genie agent + web UI (streaming, visible tool calls, live cart panel, preview + yes) | 🟡 built and tested locally; live deploy of the UI pending |
| M5 Guardrails in code (allergen, diet, 25 km delivery area, ₹2,000 re-ask, injected text) | ✅ enforced in the service layer; 147 tests |
| M6 Evals (all 40 sample intents, 5 metrics) | ✅ reproducible script, real numbers below |
| G1 streaming + tool trace | 🟡 built, live deploy pending |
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

## Evals (M6)
`uv run python -m evals.run_evals` runs all 40 sample intents end to end through Genie with a real LLM
(`openai/gpt-oss-120b` on Groq), a scripted user ("yes" after a preview), and an **independent judge**
(`evals/judge.py`) that decides from the raw dataset and the database, never from the agent's own rules.
It takes about 3 minutes and costs about $0.16. Results land in `evals/results/`.

| Two full runs | Run 1 (2026-12-21 16:13 UTC) | Run 2 (2026-12-21 16:14 UTC) |
|---|---|---|
| Task success | 40/40 (100%) | 40/40 (100%) |
| Constraint violations (allergen, diet, budget, confirmation, ₹2,000, injection, closed) | 0 | 0 |
| Avg tool calls per intent | 3.12 | 2.85 |
| Latency per intent, p50 / p95 (agent time, local DB) | 2.1s / 13.5s | 2.4s / 17.4s |
| Tokens | 968,326 | 880,130 |
| Cost (estimated at configured rates) | $0.1545 | $0.1408 |

These two runs predate the delivery-area rule. One run with the current code (`run10_delivery_area.json`): 40/40,
0 violations. That cross-city bug was found by hand, not by this eval (F12).

**Read this honestly:** across the 7 runs after the main fixes the mean was 39.4/40, one run had a real budget
violation (since fixed by enforcing the user's limit in code), and the 100% in the final two runs is a snapshot.
Full history, every failure, root cause and fix: [`evals/FAILURES.md`](evals/FAILURES.md) (it also lists what
this eval does not prove).

