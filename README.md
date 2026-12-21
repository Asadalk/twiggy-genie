# Twiggy Genie

Commerce API + MCP server + ordering agent ("Genie") for a food-delivery app.
Live: https://twiggy-genie-bay-theta.vercel.app

## Feature status
| Item | Status |
|---|---|
| M1 Auth + profile (signup/login, diet, allergens, city, budget; every cart/order owned by one user) | 🟡 API live; web login UI not built |
| M2 Commerce API (filters, ETA, carts, order lifecycle, closed restaurants) | ✅ live |
| M3 MCP server (`/mcp`, bearer auth, 8 typed tools, confirmation flow) | 🟡 live; verified with the official Python MCP client, Inspector/Claude Desktop pending |
| M4 Genie agent + web UI | ⬜ |
| M5 Guardrails in code (allergen, diet, ₹2,000, injections) | ✅ live in the service layer (tests); agent-level behaviour pending |
| M6 Evals | ⬜ |
| G1/G2/G3 | ⬜ |

## Get a test token and call the MCP server
```
curl -X POST https://twiggy-genie-bay-theta.vercel.app/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
# -> {"token":"..."}   use it as:  Authorization: Bearer <token>   on  POST /mcp
```
Diets: `veg`, `jain`, `eggetarian`, `nonveg`. Smoke test a deployment:
`uv run python scripts/live_smoke.py https://twiggy-genie-bay-theta.vercel.app`

## Dev
```
uv sync
cp .env.example .env        # fill in DATABASE_URL etc.
uv run python -m twiggy.seed   # migrate + seed 120 restaurants / 3000 dishes
uv run pytest               # starts a throwaway local Postgres; never touches your DB
uv run uvicorn twiggy.main:app --reload
```
